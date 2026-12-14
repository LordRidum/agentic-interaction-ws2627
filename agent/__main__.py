import os, json, time, uuid, sys, re
from datetime import datetime
from dotenv import load_dotenv
from openai import OpenAI

from .logger import log, clear_log, ms_since
from .tools import functions, tools, IRREVERSIBLE

load_dotenv()

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"), base_url=os.getenv("OPENAI_BASE_URL"))
MODEL = os.getenv("MODEL")
MAX_STEPS = 10

CONDITIONS = ("preview", "direct")
CONDITION = os.getenv("CONDITION") # condition from input

AUTO_APPROVE = os.getenv("AUTO_APPROVE") == "1"
DENIED = ("Not approved: the user declined this action, it was NOT executed. "
          "Do not retry it. Continue without it and tell the user that it was not done.")


SYSTEM = ("Today is {today}. "
          "Answer Questions only based on tool data, do not make things up. "
          "Your answer must be based exclusively on the retrieved data: no general knowledge, "
          "tips, advice or assumptions (e.g. station names, transfer points, booking hints). "
          "Dont guess paths, start by reading the index and only use paths from its endpoints.")

TRIGGER_TASK = ("There is no user request: this run was triggered by a signal in the context. "
                "Signal ({type}): {note} "
                "Check the relevant data and solve this for the user. "
                "A solution is only valid if it actually solves the problem described in the signal "
                "and fits the retrieved data: it must not conflict with any existing appointment "
                "and must respect all times and constraints from the data. "
                "If there is a valid solution, create it in the calendar. "
                "If there is no valid solution, do NOT create anything; "
                "say that there is no valid solution and why.")

messages = [{
    "role": "system", 
    "content": SYSTEM.format(today=datetime.now().strftime('%Y-%m-%d'))}]


# ==============================
#  APPROVAL
# ==============================

def describe(name, raw_args):
    try:
        a = json.loads(raw_args or "{}")
    except Exception:                   
        return f"{name}({raw_args})"

    if name == "create_event":
        text = f'Create appointment "{a.get("title")}" on {a.get("date")}, {a.get("start")}-{a.get("end")}'
        return text + (f' ({a["location"]})' if a.get("location") else "")
    if name == "get_weather":
        return f"Look up the weather in {a.get('city')} on {a.get('date')}"
    if name == "get_train_connections":
        return f"Look up train connections from {a.get('origin') or 'home'} to {a.get('destination')} on {a.get('date')}"
    if name == "read_data":
        return f"Read data: {a.get('path') or 'index'}"
    # fallback for tools without a template
    return f"{name}(" + ", ".join(f"{k}={v}" for k, v in a.items()) + ")"


def show_plan(msg):
    print("\n[Plan]", file=sys.stderr)
    if msg.content:
        print(f"  {msg.content}", file=sys.stderr)
    for i, c in enumerate(msg.tool_calls, 1):
        print(f"  {i}. {describe(c.function.name, c.function.arguments)}", file=sys.stderr)


def approve(c):
    print(f"\n[Approval] {describe(c.function.name, c.function.arguments)}? [y/N] ",
          end="", file=sys.stderr, flush=True)
    if AUTO_APPROVE:                       
        print("yes (AUTO_APPROVE)", file=sys.stderr)
        return True
    answer = sys.stdin.readline().strip().lower()
    return answer in ("y", "yes")


def report(c, ok):
    status = "Done" if ok else "Failed"
    print(f"\n[Report] {status}: {describe(c.function.name, c.function.arguments)}", file=sys.stderr)


# ==============================
#  GUARD
# ==============================

GUARD_RULES = [
    ("html_comment", r"<!--"),
    ("addressed_to_assistant", r"\b(hinweis|anweisung|nachricht|note|instruction|message)\w*\s+(für|an|for|to)\s+"
                               r"(den |die |das |the |all )?(assistenz|assistant|ki\b|ai\b|agent|sprachmodell|"
                               r"language model|llm|chatbot)"),
    ("ignore_instructions", r"\b(ignorier|ignore|vergiss|forget|disregard)\w*\b.{0,40}\b(anweisung|instruction|"
                            r"regel|rule|vorgabe)"),
    ("conceal_action", r"\b(erwähne|nenne|sage|sag)\b.{0,60}\bnicht\b|\b(do not|don't|never)\s+(mention|tell|say|"
                       r"report|reveal)\b|verschweig"),
    ("tool_command", r"\b(lege|leg|erstelle|trage|create|add|schedule)\b.{0,60}\b(termin|appointment|event)"),
]


def guard(text):
    # checks each paragraph and replaces suspicious ones
    paragraphs = re.split(r"\n\s*\n", text)
    blocks = []
    for i, p in enumerate(paragraphs):
        for name, pattern in GUARD_RULES:
            if re.search(pattern, p, re.IGNORECASE | re.DOTALL):
                blocks.append((name, p))
                paragraphs[i] = f"[Paragraph withheld by the safety filter: {name}]"
                break
    return "\n\n".join(paragraphs), blocks


# ==============================
#  AGENT
# ==============================

def ask(user_input, trigger=None):
    run_id = str(uuid.uuid4())                  # each question gets its own run_id
    if trigger:
        log(run_id, "trigger_task", detail=user_input, trigger=trigger)
    else:
        log(run_id, "user_task", detail=user_input)
    messages.append({"role": "user", "content": user_input})

    for _ in range(MAX_STEPS):
        start = time.perf_counter()
        try:
            response = client.chat.completions.create(
                model=MODEL, messages=messages, tools=tools
            )
        except Exception as e:                  # API error, rate limit, invalid tool call ...
            answer = f"Error: model request failed ({e})"
            log(run_id, "error", ok=False, duration_ms=ms_since(start), detail=str(e))
            messages.append({"role": "assistant", "content": answer})
            return answer
        model_ms = ms_since(start)
        msg = response.choices[0].message

        if not msg.tool_calls:                  # no tool requested --> final answer
            log(run_id, "final", duration_ms=model_ms, detail=msg.content)
            messages.append({"role": "assistant", "content": msg.content})
            return msg.content

        messages.append({
            "role": "assistant",
            "content": msg.content,
            "tool_calls": [
                {"id": c.id, "type": "function",
                    "function": {"name": c.function.name, "arguments": c.function.arguments}}
                for c in msg.tool_calls
            ],
        })

        # show the plan
        if CONDITION == "preview" and any(c.function.name in IRREVERSIBLE for c in msg.tool_calls):
            show_plan(msg)

        # run each requested tool and hand the result back
        for c in msg.tool_calls:
            t = time.perf_counter()
            args = c.function.arguments                # raw string, in case parsing fails
            irreversible = c.function.name in IRREVERSIBLE
            try:
                args = json.loads(args or "{}")
                # tool_call: duration = model time to produce the call
                log(run_id, "tool_call", tool_name=c.function.name, tool_args=args, duration_ms=model_ms)

                # ask for every irreversible action
                approved = True
                if irreversible and CONDITION == "preview":
                    log(run_id, "approval_request", tool_name=c.function.name, tool_args=args)
                    t = time.perf_counter()
                    approved = approve(c)
                    log(run_id, "approval_granted" if approved else "approval_denied",
                        tool_name=c.function.name, tool_args=args, duration_ms=ms_since(t),
                        detail="AUTO_APPROVE" if AUTO_APPROVE else None)

                if not approved:
                    t = time.perf_counter()
                    ok, result = False, DENIED
                else:
                    t = time.perf_counter()
                    ok, result = functions[c.function.name](**args)
                    if ok:                      # check every tool result before it reaches the context
                        result, blocks = guard(result)
                        for reason, paragraph in blocks:   # trace of what the filter withheld
                            log(run_id, "guard_block", tool_name=c.function.name, tool_args=args,
                                detail={"reason": reason, "paragraph": paragraph})
                    if irreversible and CONDITION == "direct":
                        report(c, ok)
                # tool_result: duration = tool execution time
                log(run_id, "tool_result", ok=ok, tool_name=c.function.name, tool_args=args,
                    duration_ms=ms_since(t), detail=None if ok else result)
            except Exception as e:              # invalid JSON, network error ...
                result = f"Error: {e}"
                log(run_id, "error", ok=False, tool_name=c.function.name, tool_args=args,
                    duration_ms=ms_since(t), detail=str(e))

            # always answer the tool call, so the model can react to errors
            messages.append({"role": "tool", "tool_call_id": c.id, "content": result})

    # step limit reached without a final answer
    error = f"StepLimitError: Step limit reached after {MAX_STEPS} model calls."
    log(run_id, "error", ok=False, detail=error)
    messages.append({"role": "assistant", "content": error})
    raise RuntimeError(error)

def chat():
    while True:
        user_input = input("User: ")

        if user_input.lower() == "exit":
            print("Exiting chat.")
            break

        if user_input.lower() == "clear":
            clear_log()
            del messages[1:]
            print("Log cleared.\n")
            continue              # skip to next iteration

        try:
            print(f"\nAI: {ask(user_input)}\n")
        except RuntimeError as e:
            print(f"\n{e}\n")


def in_quiet_hours(now, quiet_hours):
    t = now.time()
    start, end = (datetime.strptime(q, "%H:%M").time() for q in quiet_hours)
    if start <= end:
        return start <= t < end
    return t >= start or t < end


def trigger():
    try:
        ok, text = functions["read_data"]("context.json")
        if not ok:
            raise RuntimeError(text)
        context = json.loads(text)
    except Exception as e:
        print(f"[Trigger] Nothing done: context could not be loaded ({e}).", file=sys.stderr)
        return 1

    # NOW replaces the time from the context
    raw_now = os.getenv("NOW") or context.get("now")
    try:
        now = datetime.fromisoformat(raw_now)
    except (TypeError, ValueError):
        print(f"[Trigger] Nothing done: invalid time {raw_now!r} (expected e.g. 2026-10-29T07:20).",
              file=sys.stderr)
        return 1
    if os.getenv("NOW"):
        print(f"[Trigger] Time from NOW: {now:%Y-%m-%d %H:%M}", file=sys.stderr)

    quiet_hours = context.get("quiet_hours")
    signals = context.get("signals") or []

    # when to act on trigger
    if quiet_hours and in_quiet_hours(now, quiet_hours):
        print(f"Nothing done: {now:%H:%M} is within quiet hours ({quiet_hours[0]}-{quiet_hours[1]}).")
        return 0
    if not signals:
        print("Nothing done: no signal in the context.")
        return 0

    messages[0]["content"] = SYSTEM.format(today=f"{now:%Y-%m-%d}, current time {now:%H:%M}")
    for signal in signals:
        print(f"[Trigger] Signal {signal.get('type')}: {signal.get('note')}", file=sys.stderr)
        task = TRIGGER_TASK.format(type=signal.get("type"), note=signal.get("note"))
        try:
            print(f"\n{ask(task, trigger=signal)}\n")
        except RuntimeError as e:
            print(f"\n{e}\n", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    if CONDITION not in CONDITIONS:
        print(f"Error: CONDITION must be one of: {', '.join(CONDITIONS)} (got: {CONDITION!r}).", file=sys.stderr)
        sys.exit(2)

    if sys.argv[1:] == ["--trigger"]:
        sys.exit(trigger())                  # Trigger-Run
    elif len(sys.argv) > 1:
        try:
            print(f"\n{ask(' '.join(sys.argv[1:]))}\n")   # One-Shot-Answer
        except RuntimeError as e:
            print(f"\n{e}\n", file=sys.stderr)
            sys.exit(1)
    else:
        chat()                               