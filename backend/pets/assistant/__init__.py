"""
Pet Assistant: a small Claude-powered agent that answers questions about a user's pets.

Layout:
    tools.py   - read-only tools (JSON schemas + Python implementations), scoped to one user
    prompts.py - the system prompt
    agent.py   - the agent loop: call Claude, run requested tools, repeat until it answers
    fakes.py   - deterministic stand-ins for the Claude client (tests, E2E, CI)
"""
