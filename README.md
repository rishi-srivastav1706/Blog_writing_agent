# Blog Writing Agent
### Building, Debugging, and Improving a Research-Grounded Multi-Agent AI System

An AI-powered blog writing application built using **Python, LangGraph, LangChain, Groq, Tavily, Gemini, and Streamlit**.

This project explores how multi-agent workflows can be used to research topics, plan blog structures, generate individual sections, combine content, and incorporate AI-generated images.

Rather than focusing only on the final generated article, this project represents an iterative engineering journey: identifying failures, understanding their causes, and improving the reliability of an LLM-powered application.

---

## Project Overview

Generating a blog with an LLM is relatively straightforward. Generating structured, research-grounded content while managing multiple agents, external sources, uploaded documents, API limitations, and persistent conversations introduces considerably more engineering challenges.

This project was built to explore those challenges through a graph-based multi-agent architecture.

### Key Features

- **Multi-agent workflow:** Breaks blog generation into smaller tasks handled by individual workers.
- **Research integration:** Uses Tavily to retrieve external information and source evidence.
- **Structured planning:** Uses Pydantic models to structure blog plans and individual writing tasks.
- **Reference document support:** Accepts uploaded PDF, DOCX, and TXT files as additional context.
- **Graph-based orchestration:** Uses LangGraph to coordinate agents and manage workflow execution.
- **Content aggregation:** Combines generated sections into a complete Markdown blog.
- **AI image generation:** Includes a Gemini-powered image generation and placement workflow.
- **Conversation management:** Stores conversation threads, messages, and uploaded-document metadata using SQLite.

---

## Architecture

The application follows a graph-based workflow in which the main orchestrator determines the generation approach and coordinates the downstream agents.

```mermaid
flowchart TD
    A[User Input] --> B[Router]
    B --> C{Research Required?}
    C -->|Yes| D[Tavily Research]
    C -->|No| E[Orchestrator]
    D --> E
    E --> F[Blog Plan]
    F --> G[Fanout]
    G --> H[Worker Agents]
    H --> I[Reducer Subgraph]
    I --> J[Merge Content]
    J --> K[Decide Images]
    K --> L[Generate and Place Images]
    L --> M[Final Blog]
```

### Workflow Explanation

1. **Router:** Determines the blog generation mode and whether external research is required.
2. **Research:** Retrieves source information through Tavily when needed.
3. **Orchestrator:** Creates a structured blog plan and divides the topic into writing tasks.
4. **Fanout:** Distributes individual tasks to worker agents.
5. **Worker Agents:** Generate separate blog sections using the assigned task, available evidence, and uploaded reference documents.
6. **Reducer:** Combines the generated sections and coordinates subsequent processing.
7. **Image Processing:** Determines image requirements and attempts image generation and placement.
8. **Final Output:** Produces the assembled Markdown blog.

---

## Technology Stack

| Category | Technologies |
|---|---|
| Language | Python |
| Agent Framework | LangGraph |
| LLM Framework | LangChain |
| LLM Provider | Groq |
| Web Research | Tavily |
| Image Generation | Google Gemini |
| Frontend | Streamlit |
| Database | SQLite |
| Data Validation | Pydantic |
| Document Processing | PDF, DOCX, TXT |

---

## Engineering Journey: Challenges and Improvements

The most valuable part of this project was not simply connecting APIs. It was understanding what can go wrong when multiple LLM-powered components work together.

### 1. Structured Output and Parsing Failures

**Challenge:** LLM responses did not always follow the expected structured schema. Some responses returned unexpected JSON structures, causing Pydantic validation and output parsing errors.

**Improvement:** Strengthened schema validation and changed evidence collection to use deterministic processing instead of relying on an LLM to rewrite research results into a structured evidence object.

**Learning:** Structured output instructions alone do not guarantee valid output. Validation and deterministic handling are important.

### 2. Source and Citation Reliability

**Challenge:** Generated articles sometimes contained malformed links, incorrect citations, unsupported claims, and references that did not match the supplied research evidence.

**Improvement:** Introduced stricter citation instructions, retained original source URLs during research processing, and instructed worker agents to cite only supplied evidence that supports the relevant claim.

**Learning:** Retrieving sources and generating trustworthy citations are two different problems.

### 3. Context Grounding and Hallucinations

**Challenge:** When generating content from uploaded reference documents, the model could introduce technical details that were not actually present in those documents.

**Improvement:** Added explicit grounding instructions to the planning and worker stages. Personal and project-specific claims must be supported by the uploaded documents rather than inferred from project names or technology stacks.

**Learning:** A technically plausible statement is not necessarily a fact. AI systems need clear boundaries between verified information and assumptions.

### 4. Multi-Agent Coordination

**Challenge:** Dividing a large writing task into multiple smaller tasks introduces coordination and consistency challenges.

**Improvement:** Used LangGraph's graph-based workflow, task distribution, and aggregation stages to organize the generation process.

**Learning:** Multi-agent systems require deliberate task boundaries, structured state, and controlled information flow.

### 5. API and Resource Limitations

**Challenge:** External model providers impose rate limits and usage quotas. Requests can fail even when the application logic is correct.

**Improvement:** Identified provider-side limitations separately from application-level errors and treated external service availability as an operational constraint.

**Learning:** Building an AI application also means understanding API limits, resource consumption, and failure handling.

---

## Project Structure

```text
Blog_writing_agent/
│
├── backend.py
├── frontend.py
├── database.py
├── document_processor.py
├── requirements.txt
├── .env.example
├── .gitignore
├── README.md
│
├── data/
│   └── uploads/
│
└── generated_blogs/
```

*Note: Runtime folders and generated files may be created automatically. Sensitive files and local runtime data are excluded from version control.*

---

## Installation and Setup

### 1. Clone the repository

```bash
git clone https://github.com/rishi-srivastav1706/Blog_writing_agent.git
cd Blog_writing_agent
```

### 2. Create a virtual environment

**Windows:**

```powershell
python -m venv bwa
bwa\Scripts\activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Create a `.env` file in the project root:

```env
GROQ_API_TOKEN=your_groq_api_key
TAVILY_API_KEY=your_tavily_api_key
GOOGLE_API_KEY=your_google_api_key
```

Use your own API credentials. Never commit `.env` to GitHub.

### 5. Run the application

```bash
streamlit run frontend.py
```

Open the local URL provided by Streamlit in your browser.

---

## Current Limitations

This project is an ongoing engineering effort, not a claim of production-grade reliability.

Some limitations and areas requiring further improvement include:

- LLM-generated content can still contain unsupported claims.
- Citation correctness requires further automated verification.
- External API rate limits and quotas can interrupt generation.
- Image generation depends on provider availability and usage quotas.
- Generated content requires human review before publication.
- Automated evaluation of factual accuracy and writing quality remains an area for improvement.

---

## Future Improvements

- Automated citation and URL validation.
- Evidence-to-claim verification.
- Improved retry and error-handling mechanisms.
- Automated evaluation of generated content.
- Better observability and tracing across agent workflows.
- More efficient token and API usage.
- Deployment with persistent storage.
- Improved handling of conversation history and blog revisions.

---

## Key Learnings

Through this project, I explored practical engineering concepts including:

- Designing multi-agent systems with LangGraph.
- Managing graph state and workflow execution.
- Implementing structured outputs with Pydantic.
- Integrating LLMs and external APIs.
- Building research-grounded generation pipelines.
- Processing uploaded documents and passing context across agents.
- Managing persistent application data with SQLite.
- Debugging failures across interconnected AI components.
- Understanding the gap between a working prototype and a reliable AI application.

---

## Project Philosophy

**The goal was not to build an AI system that never fails. The goal was to understand why it fails, identify the underlying causes, and improve it through engineering.**

This project reflects my learning journey in building practical LLM applications and understanding the challenges involved in moving from a basic LLM workflow toward a more reliable AI system.

---

## Author

**Rishi Srivastav**

B.Tech — Computer Science and Engineering (AI & ML)

GitHub: [rishi-srivastav1706](https://github.com/rishi-srivastav1706)

---

*Built as a hands-on exploration of Agentic AI, LLM engineering, and multi-agent application development.*