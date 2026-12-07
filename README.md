# Agent

The agent only runs with the environment variable `CONDITION` set to `preview` or `direct`.
If it is missing or has another value, the agent stops with an error message.

Run in the project folder (Bash):

```bash
CONDITION=preview python -m agent "question"
CONDITION=direct python -m agent "question"
```

This returns the answer and exits.

```bash
CONDITION=preview python -m agent
```

This opens the chat. Type your question and press Enter.

- Type `exit` to quit.
- Type `clear` to clear the logs and reset the conversation.

```bash
CONDITION=direct python -m agent --trigger
```

This runs once without a question and exits. `NOW` replaces the time from the context:

```bash
NOW=2026-10-29T08:00 CONDITION=direct python -m agent --trigger   # outside quiet hours
NOW=2026-10-29T23:10 CONDITION=direct python -m agent --trigger   # inside quiet hours
```

## Approval dialog and the Amershi guidelines

The approval dialog violates G3 (*time services based on context*): it interrupts before every irreversible action, even when the request is already fully specified. Whether to ask is decided by a fixed rule, not by the user's context.
