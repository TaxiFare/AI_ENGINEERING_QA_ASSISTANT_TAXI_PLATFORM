### Phase 1 | 27/11

- **Scoping and alignment:** build a shared, coherent vision of the project, define goals and initial assumptions, and make sure both team members are on the same page
- **Scope details:** clarify the context and core problem statement, cover document management (add, edit, delete), and set project boundaries and constraints

### Phase 2 | 04/12

- Set up the initial automated workflow, starting with ticket retrieval and early processing steps
- Build the foundational API (and/or basic UI) to interact with the solution, ready to integrate upcoming components
- Launch baseline monitoring to track core metrics (request volume, latency, LLM costs, etc.)

### Phase 3 | 18/12

- RAG (Retrieval-Augmented Generation): integrate this component into the existing stack, taking time to experiment and evaluate (using a test set) to pick the most effective approaches
- Connect RAG to the assistant’s context pipeline
- Set up ongoing tracking and maintenance through RAG performance metrics, recurring evaluations, and feedback loops

### Phase 4 | 08/01

- Explore an agentic approach and define its scope, goals, and guardrails (if remaining time allows)
- Build and finalize the monitoring and observability stack (Prometheus, Grafana, alerts, etc.) to visualize metrics across the full project
- Secure access to the project and documents (authentication, role-based access control, overall security)
- Document and justify architectural decisions based on the problem, context, and constraints, identify missing pieces, and structure a clear end-to-end project presentation (slides + Streamlit, or all within Streamlit tabs)

### Defense 11/01-15/01
