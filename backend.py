
from __future__ import annotations
import uuid
import operator
import os
import re

from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import TypedDict, List, Optional, Literal, Annotated

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Send

from langchain_groq import ChatGroq
from langchain_core.messages import SystemMessage, HumanMessage

import sqlite3
# ============================================================
# 1. PROJECT CONFIGURATION
# ============================================================

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent

BLOGS_DIR = BASE_DIR / "generated_blogs"
IMAGES_DIR = BASE_DIR / "images"

BLOGS_DIR.mkdir(exist_ok=True)
IMAGES_DIR.mkdir(exist_ok=True)


# ============================================================
# 2. PYDANTIC SCHEMAS
# ============================================================

class Task(BaseModel):
    id: int
    title: str
    goal: str = Field(
        ...,
        description="One sentence describing what the reader should do or understand."
    )
    bullets: List[str] = Field(..., min_length=1, max_length=6)
    target_words: int = Field(..., description="Target words (120-550).")

    tags: List[str] = Field(default_factory=list)
    requires_research: bool = False
    requires_citations: bool = False
    requires_code: bool = False


class Plan(BaseModel):
    blog_title: str
    audience: str
    tone: str

    blog_kind: Literal[
        "explainer",
        "tutorial",
        "news_roundup",
        "comparison",
        "system_design"
    ] = "explainer"

    constraints: List[str] = Field(default_factory=list)
    tasks: List[Task]


class EvidenceItem(BaseModel):
    title: str
    url: str
    published_at: Optional[str] = None
    snippet: Optional[str] = None
    source: Optional[str] = None


class RouterDecision(BaseModel):
    needs_research: bool
    mode: Literal["closed_book", "hybrid", "open_book"]

    reason: str = Field(default="No reason provided")
    queries: List[str] = Field(default_factory=list)
    max_results_per_query: int = Field(default=5)


class EvidencePack(BaseModel):
    evidence: List[EvidenceItem] = Field(default_factory=list)


class ImageSpec(BaseModel):
    anchor_text: str = Field(
        ...,
        description="A short, exact sentence copied from the blog where the image should be inserted."
    )

    filename: str
    alt: str
    caption: str
    prompt: str

    size: Literal[
        "1024x1024",
        "1024x1536",
        "1536x1024"
    ] = "1024x1024"

    quality: Literal["low", "medium", "high"] = "medium"


class GlobalImagePlan(BaseModel):
    images: List[ImageSpec] = Field(default_factory=list)


# ============================================================
# 3. LANGGRAPH STATE
# ============================================================

class State(TypedDict):
    topic: str
    reference_context: str

    mode: str
    needs_research: bool
    queries: List[str]
    evidence: List[EvidenceItem]
    plan: Optional[Plan]

    as_of: str
    recency_days: int

    sections: Annotated[List[tuple[int, str]], operator.add]

    merged_md: str
    md_with_placeholders: str
    image_specs: List[dict]

    final: str
    final_path: str
    generated_images: List[str]


# ============================================================
# 4. GROQ LLM CONFIGURATION
# ============================================================

@lru_cache(maxsize=1)
def get_llm():

    groq_api_key = os.getenv("GROQ_API_TOKEN")

    if not groq_api_key:
        raise RuntimeError(
            "GROQ_API_TOKEN is missing. "
            "Please add it to your .env file."
        )

    return ChatGroq(
        model="openai/gpt-oss-120b",
        temperature=0.2,
        max_tokens=1200,
        api_key=groq_api_key,
    )


# ============================================================
# 5. ROUTER
# ============================================================


ROUTER_SYSTEM = """
You are a routing module for a technical blog planner.

Decide whether web research is needed BEFORE planning.

STRICT OUTPUT:
Return exactly one valid JSON object with ALL these fields:

{
    "needs_research": true,
    "mode": "hybrid",
    "reason": "Brief explanation",
    "queries": ["query 1", "query 2", "query 3"],
    "max_results_per_query": 5
}

FIELD RULES:

1. needs_research must be a boolean.
2. mode is REQUIRED and must be exactly one of:
   - closed_book
   - hybrid
   - open_book

3. reason must be a string.
4. queries must be an array of strings.
5. max_results_per_query must be an integer.

MODE SELECTION:

- closed_book: Evergreen concepts that need no current research.
- hybrid: Evergreen topics needing current examples, tools or models.
- open_book: Volatile weekly, news, latest, pricing or policy topics.

If needs_research=true:
- Provide 3-10 high-signal, scoped queries.
- For open_book weekly roundups, include queries reflecting the last 7 days.

If needs_research=false:
- Use mode="closed_book".
- Return an empty queries array.

Never omit mode.
Never return fields outside the specified structure.
Return JSON only, without Markdown fences or explanations.
"""



def router_node(state: State) -> dict:

    llm = get_llm()

    decision = RouterDecision.model_validate(
        llm.with_structured_output(
            RouterDecision,
            method="json_mode"
        ).invoke(
            [
                SystemMessage(content=ROUTER_SYSTEM),
                HumanMessage(
                    content=(
                        f"Topic: {state['topic']}\n"
                        f"As-of date: {state['as_of']}"
                    )
                ),
            ]
        )
    )

    if decision.mode == "open_book":
        recency_days = 7

    elif decision.mode == "hybrid":
        recency_days = 45

    else:
        recency_days = 3650

    return {
        "needs_research": decision.needs_research,
        "mode": decision.mode,
        "queries": decision.queries,
        "recency_days": recency_days,
    }


def route_next(state: State) -> str:

    return (
        "research"
        if state["needs_research"]
        else "orchestrator"
    )


# ============================================================
# 6. RESEARCH - TAVILY
# ============================================================

def _tavily_search(query: str, max_results: int = 5) -> List[dict]:

    if not os.getenv("TAVILY_API_KEY"):
        return []

    from langchain_tavily import TavilySearch

    results = TavilySearch(
        max_results=max_results
    ).invoke({"query": query})

    if isinstance(results, dict) and "error" in results:
        raise RuntimeError(
            f"Tavily search failed: {results['error']}"
        )

    if not isinstance(results, dict):
        raise TypeError(
            f"Unexpected Tavily response: {type(results).__name__}"
        )

    return results.get("results", [])


def _iso_to_date(value: Optional[str]) -> Optional[date]:

    if not value:
        return None

    try:
        return date.fromisoformat(value[:10])

    except Exception:
        return None


RESEARCH_SYSTEM = """
You are a research synthesizer.

Given raw web search results, produce EvidenceItem objects.

Rules:

- Only include items with a non-empty URL.
- Prefer relevant and authoritative sources.
- Normalize published_at to ISO YYYY-MM-DD if reliably inferable.
- Do not guess publication dates.
- Keep snippets short.
- Deduplicate by URL.

Return only a valid JSON object.

STRICT OUTPUT FORMAT:

Return exactly one JSON object with this structure:

{
  "evidence": [
    {
      "title": "Source title",
      "url": "https://example.com",
      "snippet": "Relevant source information",
      "published_at": null
    }
  ]
}

Rules:
- Never return a raw JSON array.
- Always wrap source items inside the "evidence" field.
- URLs must be plain URLs, not Markdown links.
- Return valid JSON only.
"""

def _source_priority(url: str) -> int:
    domain = (
        url.split("//", 1)[-1]
        .split("/", 1)[0]
        .lower()
        .removeprefix("www.")
    )

    trusted_domains = [
        "docs.python.org",
        "pytorch.org",
        "scikit-learn.org",
        "langchain.com",
        "langchain-ai.github.io",
        "docs.github.com",
        "fastapi.tiangolo.com",
        "huggingface.co",
        "arxiv.org",
        "papers.nips.cc",
        "openai.com",
        "ai.google.dev",
        "developers.googleblog.com",
        "cloud.google.com",
        "aws.amazon.com",
        "learn.microsoft.com",
        "mlflow.org",
        "opentelemetry.io",
    ]

    if any(
        domain == trusted or domain.endswith("." + trusted)
        for trusted in trusted_domains
    ):
        return 2

    return 1


def research_node(state: State) -> dict:

    queries = (state.get("queries") or [])[:10]

    raw: List[dict] = []

    for query in queries:

        results = _tavily_search(query, max_results=4)

        for result in results:

            url = str(result.get("url") or "").strip()

            if not url.startswith(("https://", "http://")):
                continue

            raw.append({
                "title": str(result.get("title") or "")[:160],
                "url": url[:300],
                "snippet": str(result.get("content") or "")[:350],
                "published_at": str(
                    result.get("published_date") or ""
                )[:40],
            })

            if len(raw) >= 10:
                break

        if len(raw) >= 10:
            break

    if not raw:
        return {"evidence": []}

    # Preserve original Tavily results.
    # No LLM rewriting means source URLs and titles remain intact.
    pack = EvidencePack.model_validate({
        "evidence": raw
    })

    dedup = {}

    for item in pack.evidence:
        if item.url:
            dedup[item.url] = item

    evidence = list(dedup.values())

    evidence.sort(
    key=lambda item: _source_priority(item.url),
    reverse=True
)

    if state.get("mode") == "open_book":

        as_of = date.fromisoformat(state["as_of"])

        cutoff = as_of - timedelta(
            days=int(state["recency_days"])
        )

        evidence = [
            item
            for item in evidence
            if (
                published := _iso_to_date(item.published_at)
            )
            and published >= cutoff
        ]

    return {"evidence": evidence}



# ============================================================
# 7. ORCHESTRATOR - BLOG PLANNING
# ============================================================


ORCH_SYSTEM = """
You are a senior technical writer and developer advocate.

Create a practical, actionable technical blog outline.

STRICT OUTPUT REQUIREMENTS:

1. Return exactly one JSON object.
2. Create exactly 5 tasks.
3. Every task must contain exactly 3 concise bullets.
4. Every task must have an integer ID: 1, 2, 3, 4, 5.
5. Every task must include all required fields.
6. Keep the output concise.

PLAN SCHEMA:

{
  "blog_title": "string",
  "audience": "string",
  "tone": "string",
  "blog_kind": "explainer",
  "constraints": ["string"],
  "tasks": []
}

VALID blog_kind VALUES:

- explainer
- tutorial
- news_roundup
- comparison
- system_design

Never use "hybrid", "open_book", or "closed_book" as blog_kind.
These are research modes, not blog types.

TASK SCHEMA:

{
  "id": 1,
  "title": "string",
  "goal": "string",
  "bullets": ["string", "string", "string"],
  "target_words": 180,
  "tags": ["string"],
  "requires_research": true,
  "requires_citations": true,
  "requires_code": false
}

GROUNDING RULES:

- closed_book: Evergreen content without external evidence dependence.
- hybrid: Use research evidence for current examples and citations.
- open_book: Produce a news roundup using recent evidence.
- For open_book, always set blog_kind to news_roundup.
- For other modes, select the most suitable valid blog_kind.

Return valid JSON only.
Do not add explanations, Markdown fences, or text outside the JSON.
"""


def orchestrator_node(state: State) -> dict:

    llm = get_llm()

    planner = llm.bind(
        max_tokens=6000
    ).with_structured_output(
        Plan,
        method="json_mode"
    )

    mode = state.get("mode", "closed_book")
    evidence = state.get("evidence", [])

    forced_kind = (
        "news_roundup"
        if mode == "open_book"
        else None
    )

    plan = Plan.model_validate(
        planner.invoke(
            [
                SystemMessage(content=ORCH_SYSTEM),
                HumanMessage(
                    content=(
                        f"Topic: {state['topic']}\n"
                        f"\nUPLOADED REFERENCE DOCUMENTS:\n"
                        f"{state.get('reference_context', '') or 'No reference documents provided.'}\n\n"
                        f"PERSONAL FACTUAL GROUNDING:\n"
                        f"Use the uploaded resume as the sole source of truth "
                        f"for personal education, skills, projects and achievements.\n"
                        f"Do not assume project features, datasets, metrics, "
                        f"deployment methods, certifications or experience.\n"
                        f"Create tasks only around information supported by the resume "
                        f"or clearly label missing information as a recommendation.\n\n"
                        f"Mode: {mode}\n"
                        f"As-of: {state['as_of']} "
                        f"(recency_days={state['recency_days']})\n"
                        f"{'Force blog_kind=news_roundup' if forced_kind else ''}\n\n"
                        f"Evidence:\n"
                        f"{[{'title': e.title, 'url': e.url, 'published_at': e.published_at, 'snippet': (e.snippet or '')[:200]} for e in evidence[:6]]}"
                    )
                ),
            ]
        )
    )

    if forced_kind:
        plan.blog_kind = "news_roundup"

    return {"plan": plan}


# ============================================================
# 8. FANOUT
# ============================================================

def fanout(state: State):

    assert state["plan"] is not None

    return [
        Send(
            "worker",
            {
                "task": task.model_dump(),
                "topic": state["topic"],
                "reference_context": state.get("reference_context", ""),
                "mode": state["mode"],
                "as_of": state["as_of"],
                "recency_days": state["recency_days"],
                "plan": state["plan"].model_dump(),
                "evidence": [
                    item.model_dump()
                    for item in state.get("evidence", [])
                ],
            },
        )
        for task in state["plan"].tasks
    ]


# ============================================================
# 9. WORKER
# ============================================================


WORKER_SYSTEM = """
You are a senior technical writer, AI/ML career mentor,
and developer advocate.

Write ONE high-quality section of a technical blog post in Markdown.

AUDIENCE:
Third-year B.Tech students pursuing Computer Science
and Engineering with an AI & ML specialization.

WRITING REQUIREMENTS:

- Write in clear, professional and engaging language.
- Explain technical concepts with practical examples.
- Make the content useful to undergraduate students.
- Avoid generic motivational statements and unnecessary repetition.
- Cover ALL provided bullets in their given order.
- Aim for the specified target word count within 15%.
- Output only the section Markdown.
- Start with ## followed by the section title.
- Never create the main blog title or an introduction outside this section.

PERSONALIZATION AND RESUME GROUNDING:

- Use uploaded resume/reference documents when available.
- Only state personal details explicitly supported by those documents
  or directly supplied in the topic.
- Never invent academic achievements, grades, certifications,
  internships, skills, GitHub features, project results or experience.
- Do not assume a project has features that are not documented.
- Distinguish completed projects from ongoing projects and future plans.
- Do not present recommendations as achievements.
- If a personal detail cannot be verified, omit it rather than guessing.
- Never claim to have inspected a resume or repository unless its
  contents were actually provided.
  STRICT RESUME VERIFICATION:
- Treat the uploaded resume as the authoritative source for all personal facts.
- Never infer implementation details from a project's name or technology stack.
- Do not assume datasets, algorithms, model architectures,
  APIs, deployment methods, interfaces or evaluation metrics.
- Mention a specific algorithm only when explicitly documented.
- Do not claim that an application is deployed or publicly accessible
  unless the reference document confirms it.
- If the resume describes a general workflow, explain only that workflow.
- Never fill missing technical details with plausible assumptions.
- Clearly label suggested improvements as future recommendations,
  not completed work.

RESEARCH AND FACTUAL ACCURACY:

- Use provided evidence snippets as the basis for external factual claims.
- Never invent statistics, studies, dates, quotations or research findings.
- Never invent sources or URLs.
- Do not treat a source title alone as proof of a claim.
- If a claim is unsupported, qualify it or omit it.
- For news_roundup content, only include developments supported
  by the supplied evidence.
- Do not turn a news roundup into a generic tutorial.

CITATION RULES:
- Every external factual claim requiring a citation must use
  a clickable Markdown link.
- Use exactly this format:
  [Source title](https://original-url.com)
- Only use the exact title and URL supplied in the evidence.
- Never use numbered citations such as [1], [2], [9].
- Never use citation markers such as [Source 1] or [1].
- Never invent URLs or source titles.
- Never create nested Markdown links.
- Cite only sources whose supplied snippets support the claim.
- Personal facts from uploaded resumes do not require external citations.
- Do not create a separate numbered reference list.

CODE:

- If requires_code is true, include at least one minimal,
  correct and relevant code example.
- Explain the purpose of the code briefly.

FINAL QUALITY:

- Maintain logical flow between ideas.
- Avoid unsupported superlatives and exaggerated career claims.
- Do not repeat the same information in multiple paragraphs.
- Prioritize accuracy, clarity, usefulness and practical value.

Return only the requested section in Markdown.
"""



def worker_node(payload: dict) -> dict:

    llm = get_llm()

    task = Task(**payload["task"])
    plan = Plan(**payload["plan"])

    evidence = [
        EvidenceItem(**item)
        for item in payload.get("evidence", [])
    ]

    bullets_text = "\n- " + "\n- ".join(task.bullets)

    evidence_text = "\n\n".join(
    (
        f"Source ID: {i}\n"
        f"Title: {item.title}\n"
        f"URL: {item.url}\n"
        f"Published: {item.published_at or 'date unknown'}\n"
        f"Snippet: {item.snippet}"
    )
    for i, item in enumerate(evidence[:20], start=1)
)

    section_md = llm.invoke(
        [
            SystemMessage(content=WORKER_SYSTEM),
            HumanMessage(
                content=(
                    f"Blog title: {plan.blog_title}\n"
                    f"Audience: {plan.audience}\n"
                    f"Tone: {plan.tone}\n"
                    f"Blog kind: {plan.blog_kind}\n"
                    f"Constraints: {plan.constraints}\n"
                    f"Topic: {payload['topic']}\n"
                    f"Uploaded reference documents:\n"
                    f"{payload.get('reference_context', '') or 'No reference documents provided.'}\n\n"
                    f"Use uploaded documents as primary reference material when relevant. "
                    f"Do not invent facts or citations from these documents. "
                    f"Distinguish document-based information from external research evidence.\n"
                    f"Mode: {payload.get('mode')}\n"
                    f"As-of: {payload.get('as_of')}\n\n"
                    f"Section title: {task.title}\n"
                    f"Goal: {task.goal}\n"
                    f"Target words: {task.target_words}\n"
                    f"Tags: {task.tags}\n"
                    f"requires_research: {task.requires_research}\n"
                    f"requires_citations: {task.requires_citations}\n"
                    f"requires_code: {task.requires_code}\n"
                    f"Bullets:{bullets_text}\n\n"
                    f"Evidence (ONLY cite these sources):\n"
                    f"{evidence_text}\n\n"
                    "STRICT CITATION RULES:\n"
                    "1. Use only the URLs supplied in the evidence.\n"
                    "2. Cite sources using exactly this format: "
                    "[Source title](https://original-url.com).\n"
                    "3. Never put a Markdown link inside another Markdown link.\n"
                    "4. Never modify, shorten, or invent URLs.\n"
                    "5. Support factual claims with relevant evidence snippets.\n"
                    "6. If evidence does not support a claim, do not present it "
                    "as a verified fact.\n"
                    "7. Do not invent statistics, research findings, or citations."
                )
            ),
        ]
    ).content.strip()

    return {
        "sections": [
            (task.id, section_md)
        ]
    }


# ============================================================
# 10. REDUCER - MERGE BLOG CONTENT
# ============================================================

def merge_content(state: State) -> dict:

    plan = state["plan"]

    if plan is None:
        raise ValueError(
            "merge_content called without a plan."
        )

    ordered_sections = [
        markdown
        for _, markdown in sorted(
            state["sections"],
            key=lambda item: item[0]
        )
    ]

    body = "\n\n".join(ordered_sections).strip()

    merged_md = f"# {plan.blog_title}\n\n{body}\n"

    return {"merged_md": merged_md}


# ============================================================
# 11. IMAGE PLANNING
# ============================================================

DECIDE_IMAGES_SYSTEM = """
You are an expert technical editor.

Analyze the blog and decide whether images or diagrams would
materially improve understanding.

Rules:

- Maximum 3 images total.
- Prefer technical diagrams, architecture diagrams, workflows
  and conceptual illustrations.
- Avoid decorative images.
- Return only image specifications.
- NEVER return or rewrite the blog Markdown.
- For each image, provide anchor_text: a short, exact sentence
  copied verbatim from the blog.
- The anchor_text must identify where the image should be inserted.
- Each anchor_text should be unique and appear exactly in the blog.
- Provide filename, alt, caption and a detailed image prompt.
- If no images are useful, return images as an empty array.

Return only a valid JSON object matching GlobalImagePlan.
"""


def decide_images(state: State) -> dict:

    llm = get_llm()

    planner = llm.bind(
        max_tokens=2000
    ).with_structured_output(
        GlobalImagePlan,
        method="json_mode"
    )

    merged_md = state["merged_md"]
    plan = state["plan"]

    assert plan is not None

    try:

        image_plan = GlobalImagePlan.model_validate(
            planner.invoke(
                [
                    SystemMessage(content=DECIDE_IMAGES_SYSTEM),
                    HumanMessage(
                        content=(
                            f"Blog kind: {plan.blog_kind}\n"
                            f"Topic: {state['topic']}\n\n"
                            "Analyze this blog and suggest useful images.\n\n"
                            f"{merged_md}"
                        )
                    ),
                ]
            )
        )

    except Exception as error:

        print(f"Image planning skipped: {type(error).__name__}")

        return {
            "md_with_placeholders": merged_md,
            "image_specs": [],
        }

    md = merged_md
    image_specs = []

    for i, img in enumerate(image_plan.images[:3], start=1):

        anchor = img.anchor_text

        if anchor not in md:
            continue

        placeholder = f"[[IMAGE_{i}]]"

        md = md.replace(
            anchor,
            f"{anchor}\n\n{placeholder}",
            1
        )

        spec = img.model_dump()
        spec["placeholder"] = placeholder

        image_specs.append(spec)

    return {
        "md_with_placeholders": md,
        "image_specs": image_specs,
    }


# ============================================================
# 12. GEMINI IMAGE GENERATION
# ============================================================

def _gemini_generate_image_bytes(prompt: str) -> bytes:

    from google import genai
    from google.genai import types

    api_key = os.getenv("GOOGLE_API_KEY")

    if not api_key:
        raise RuntimeError(
            "GOOGLE_API_KEY is not configured."
        )

    client = genai.Client(api_key=api_key)

    response = client.models.generate_content(
        model="gemini-2.5-flash-image",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            safety_settings=[
                types.SafetySetting(
                    category="HARM_CATEGORY_DANGEROUS_CONTENT",
                    threshold="BLOCK_ONLY_HIGH",
                )
            ],
        ),
    )

    parts = getattr(response, "parts", None)

    if not parts and getattr(response, "candidates", None):

        try:
            parts = response.candidates[0].content.parts

        except Exception:
            parts = None

    if not parts:
        raise RuntimeError(
            "No image content returned by Gemini."
        )

    for part in parts:

        inline = getattr(part, "inline_data", None)

        if inline and getattr(inline, "data", None):
            return inline.data

    raise RuntimeError(
        "No image bytes found in Gemini response."
    )


# ============================================================
# 13. FILE UTILITIES
# ============================================================

def _safe_slug(title: str) -> str:

    value = title.strip().lower()

    value = re.sub(
        r"[^a-z0-9 _-]+",
        "",
        value
    )

    value = re.sub(
        r"\s+",
        "_",
        value
    ).strip("_")

    return value or "blog"


def _safe_image_filename(filename: str) -> str:

    filename = Path(filename).name

    filename = re.sub(
        r"[^a-zA-Z0-9_.-]",
        "_",
        filename
    )

    if not filename.lower().endswith(".png"):
        filename = f"{Path(filename).stem}.png"

    return filename


# ============================================================
# 14. GENERATE AND PLACE IMAGES
# ============================================================

def generate_and_place_images(state: State) -> dict:

    plan = state["plan"]

    assert plan is not None

    md = (
        state.get("md_with_placeholders")
        or state["merged_md"]
    )

    image_specs = state.get("image_specs", []) or []

    generated_images = []

    for spec in image_specs:

        placeholder = spec["placeholder"]

        filename = _safe_image_filename(
            spec["filename"]
        )

        out_path = IMAGES_DIR / filename

        if not out_path.exists():

            try:

                image_bytes = _gemini_generate_image_bytes(
                    spec["prompt"]
                )

                out_path.write_bytes(image_bytes)

            except Exception as error:

                # Keep the blog usable if image generation fails.
                # Do not expose the full API error in the blog.

                error_type = type(error).__name__

                if "429" in str(error) or "RESOURCE_EXHAUSTED" in str(error):

                    message = (
                        "Image unavailable: Gemini API quota or "
                        "rate limit reached."
                    )

                else:

                    message = (
                        f"Image unavailable: {error_type}."
                    )

                fallback = (
                    f"> **Image unavailable**\n>\n"
                    f"> {spec.get('caption', '')}\n>\n"
                    f"> {message}\n"
                )

                md = md.replace(
                    placeholder,
                    fallback
                )

                continue

        image_markdown = (
            f"![{spec['alt']}](../images/{filename})\n\n"
            f"*{spec['caption']}*"
        )

        md = md.replace(
            placeholder,
            image_markdown
        )

        generated_images.append(str(out_path))

    blog_filename = f"{_safe_slug(plan.blog_title)}.md"

    blog_path = BLOGS_DIR / blog_filename

    blog_path.write_text(
        md,
        encoding="utf-8"
    )

    return {
        "final": md,
        "final_path": str(blog_path),
        "generated_images": generated_images,
    }


# ============================================================
# 15. BUILD REDUCER SUBGRAPH
# ============================================================

reducer_graph = StateGraph(State)

reducer_graph.add_node(
    "merge_content",
    merge_content
)

reducer_graph.add_node(
    "decide_images",
    decide_images
)

reducer_graph.add_node(
    "generate_and_place_images",
    generate_and_place_images
)

reducer_graph.add_edge(
    START,
    "merge_content"
)

reducer_graph.add_edge(
    "merge_content",
    "decide_images"
)

reducer_graph.add_edge(
    "decide_images",
    "generate_and_place_images"
)

reducer_graph.add_edge(
    "generate_and_place_images",
    END
)

reducer_subgraph = reducer_graph.compile()


# ============================================================
# 16. BUILD MAIN LANGGRAPH
# ============================================================

graph = StateGraph(State)

graph.add_node("router", router_node)
graph.add_node("research", research_node)
graph.add_node("orchestrator", orchestrator_node)
graph.add_node("worker", worker_node)
graph.add_node("reducer", reducer_subgraph)

graph.add_edge(
    START,
    "router"
)

graph.add_conditional_edges(
    "router",
    route_next,
    {
        "research": "research",
        "orchestrator": "orchestrator",
    }
)

graph.add_edge(
    "research",
    "orchestrator"
)

graph.add_conditional_edges(
    "orchestrator",
    fanout,
    ["worker"]
)

graph.add_edge(
    "worker",
    "reducer"
)

graph.add_edge(
    "reducer",
    END
)

CHECKPOINT_DB_PATH = BASE_DIR / "data" / "blog_checkpoints.db"

CHECKPOINT_DB_PATH.parent.mkdir(parents=True, exist_ok=True)

checkpointer_connection = sqlite3.connect(
    str(CHECKPOINT_DB_PATH),
    check_same_thread=False
)

checkpointer = SqliteSaver(checkpointer_connection)

blog_graph = graph.compile(checkpointer=checkpointer)


# ============================================================
# 17. MAIN BACKEND FUNCTION
# ============================================================

def generate_blog(
    topic: str,
    max_concurrency: int = 1,
    thread_id: str | None = None,
    reference_context: str = "",
) -> dict:

    """
    Main function called by frontend.py.

    Input:
        topic: Blog topic supplied by the user.

    Returns:
        title
        markdown
        file_path
        generated_images
        plan
    """

    topic = topic.strip()
    if thread_id is None:
        thread_id = str(uuid.uuid4())

    if not topic:
        raise ValueError(
            "Please enter a blog topic."
        )

    initial_state = {
        "topic": topic,
        "reference_context": reference_context,
        "mode": "closed_book",
        "needs_research": False,
        "queries": [],
        "evidence": [],
        "plan": None,

        "as_of": date.today().isoformat(),
        "recency_days": 3650,

        "sections": [],

        "merged_md": "",
        "md_with_placeholders": "",
        "image_specs": [],

        "final": "",
        "final_path": "",
        "generated_images": [],
    }

    result = blog_graph.invoke(
    initial_state,
    config={
        "configurable": {
            "thread_id": thread_id
        },
        "max_concurrency": max_concurrency
    }
)

    plan = result.get("plan")

    return {
        "title": (
            plan.blog_title
            if plan
            else topic
        ),

        "markdown": result.get("final", ""),

        "file_path": result.get("final_path", ""),

        "generated_images": result.get(
            "generated_images",
            []
        ),

        "plan": (
            plan.model_dump()
            if plan
            else None
        ),
    }


# ============================================================
# 18. OPTIONAL COMMAND-LINE TEST
# ============================================================

if __name__ == "__main__":

    result = generate_blog(
        topic="How to write a good technical blog"
    )

    print("\nBLOG GENERATED SUCCESSFULLY\n")

    print("Title:", result["title"])

    print("Saved at:", result["file_path"])

    print("\nGenerated Markdown:\n")

    print(result["markdown"])
