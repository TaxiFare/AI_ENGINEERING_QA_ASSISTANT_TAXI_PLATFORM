## Questions

1. User: Who will use the solution?
2. Friction: What task or decision do you want to improve?
3. Expected outcome: What should the system produce?
4. Business metric: How will you know the proposal is useful?
5. Data, documents, or APIs: What do you actually have access to?
6. Refusal: In what case should the system say “I don’t know” or ask for human validation?
7. Candidate vertical: MLOps, Workflow, RAG, or Agent, with one sentence of justification.

## Answers

1. SDET or Dev team.
2. Remove the QA bottleneck.
3. Reduce effort for writing test cases, test case updates, automated tests (new and regression), and smart execution; indirectly reduce the number of / need for flaky and heavy end-to-end tests.
4. TTL, reduced regression.
5. Source code, user stories, functional specs, reference cases.
6.

   **For test generation:** It should have access to the source code and current set of automated tests, so it shouldn’t make up or duplicate functions or tests. It should always comment `#aigen` on top of its code changes and never merge any PR on its own.

   **For test case generation:** It should have access to the current test cases, user stories, and specs. If one of them is not in the expected format or lacks information, it should stop and leave a comment / ask for feedback. For what’s in the spec and clear, generate a test/test case; for what is missing or unclear, never assume and always ask for clarification.

7. Needs discussion:

   **Possibilities:**

### 7.1 Chat assistant (RAG + Agent + Workflow)

You give the ticket ID and the command, e.g., “write a test case for this,” “automate this,” or “implement this ticket.”

- It needs access to the user stories, functional specs, and source code.
- Access to GitHub.
- Access to Jira.
- This sounds more agentic. It could be watered down and reduced to only RAG, so it only has access to those and generates what is asked, but the output is plain text.

Features could be further reduced:

- No coding, only test case generation.
- Only smart test run suggestions based on code changes.

### 7.2 Workflow + RAG

You have a Jira board, and the LLM has access to the codebase. Certain movements on the board (state changes) trigger certain actions, possibly through webhooks:

- **Ticket moved to ready for TC** → action triggers → ticket contents are sent to the LLM API → response (test case or feedback) generated → response commented into the Jira ticket → ticket moved to the previous or next state based on the response, possibly assigned to a human.
- **Ticket moved to ready for QA** → action triggers → ticket contents + PR delta are sent to the LLM API → response generated (run this set of test cases) → either another API is triggered to run tests or the response is written into the ticket for human interaction.
- **PR created** → action triggers → PR delta and ticket contents are sent to the LLM API → code or feedback generated → either comment feedback on the PR, commit tests to the PR, or create a new PR for tests → ask for human interaction.

This could be watered down to only writing test cases and commenting on tickets, with no code generation **(Workflow + RAG)**.

Or it could be further watered down to only workflow, with no recognition of previously written cases **(only Workflow, no RAG)**.
