"""Some of the listed models may be answered by a second model server.

Offline: no database, no model. CHIRON_MCP_ASK_SERVER_MODELS names the listed ids that
live on the server at CHIRON_MCP_ASK_SERVER_URL. A question for one of them is sent
there and nowhere else, with none of the deployment's own keys; every other model is
answered as before; and no refusal ever moves a question, or the default, from one
server to the other.

    .venv/bin/python tests/ask_model_server.py
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
MODE = sys.argv[1] if len(sys.argv) > 1 else "main"
tmp = tempfile.mkdtemp()
OPUS, HAIKU = "us.anthropic.claude-opus-5-5", "us.anthropic.claude-haiku-5-5"
QWEN, OSS = "qwen3.8-27b", "gpt-oss-120b"
TOKEN, OWN_KEY, OWN_LOGIN = "token-for-the-second-server", "key-of-the-own-provider", "login-of-the-own-provider"

settings = dict(
    CHIRON_MCP_USERNAME="tester", CHIRON_MCP_STATE_DIR=os.path.join(tmp, "state"), CHIRON_MCP_TRACE="0",
    # a model of the second server is listed first on purpose: it must not become the default
    CHIRON_MCP_ASK_MODELS=f"{QWEN}=Qwen (other server),{OPUS}=Opus 5.5,{HAIKU}=Haiku 5.5,{OSS}=gpt-oss (other server)",
    CHIRON_MCP_ASK_SERVER_MODELS=f" {QWEN}, {OSS} ,not-on-the-list,",
    CHIRON_MCP_ASK_SERVER_URL="http://translator:4000/",
    CHIRON_MCP_ASK_SERVER_TOKEN=TOKEN,
    CHIRON_MCP_ASK_SERVER_MAX_OUTPUT=f"{OSS}=8000",
    ANTHROPIC_MODEL=HAIKU, CLAUDE_CODE_USE_BEDROCK="1", AWS_PROFILE="some-profile",
    ANTHROPIC_API_KEY=OWN_KEY, CLAUDE_CODE_OAUTH_TOKEN=OWN_LOGIN,
)
if MODE == "nourl":
    settings["CHIRON_MCP_ASK_SERVER_URL"] = ""
if MODE == "onlyserver":
    settings["CHIRON_MCP_ASK_MODELS"] = f"{QWEN}=Qwen,{OSS}=gpt-oss"
if MODE == "capall":
    settings["CHIRON_MCP_ASK_SERVER_MAX_OUTPUT"] = "6000"
if MODE == "off":
    for k in [k for k in settings if k.startswith("CHIRON_MCP_ASK_SERVER_")]:
        settings[k] = ""
for k in ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "DISABLE_PROMPT_CACHING",
          "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS", "CLAUDE_CODE_MAX_OUTPUT_TOKENS"):
    os.environ.pop(k, None)
os.environ.update(settings)

from chiron_mcp import webapp as W  # noqa: E402

fails: list[str] = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}"[:220])
    if not ok:
        fails.append(name)


ids = [m["id"] for m in W.offered_models()]

if MODE == "main":
    check("all four models are on the menu, in the listed order", ids == [QWEN, OPUS, HAIKU, OSS], str(ids))
    check("only the named, listed ids are on the second server",
          W.on_server(QWEN) and W.on_server(OSS) and not W.on_server(HAIKU) and not W.on_server(OPUS)
          and not W.on_server(None) and not W.on_server(""))
    check("the default is one of the deployment's own models, even with another listed first",
          W.default_model() == HAIKU, str(W.default_model()))
    check("no pick is the deployment's own default", W.pick_model(None) == HAIKU)
    check("a pick of a model on the second server is honoured", W.pick_model(QWEN) == QWEN and W.pick_model(OSS) == OSS)
    check("a pick off the list is still ignored", W.pick_model("not-on-the-list") == HAIKU)

    cmd = W._claude_command("claude", "How many?", ["--session-id", "t1"], Path("/tmp/x.json"), QWEN)
    check("the CLI is told the model", "--model" in cmd and cmd[cmd.index("--model") + 1] == QWEN)

    e = W.model_env(QWEN)
    check("a question for that model goes to the second server, with its key",
          e.get("ANTHROPIC_BASE_URL") == "http://translator:4000" and e.get("ANTHROPIC_AUTH_TOKEN") == TOKEN,
          str(e.get("ANTHROPIC_BASE_URL")))
    check("every model slot is pinned to it, so no helper call goes anywhere else",
          all(e.get(s) == QWEN for s in W._MODEL_SLOTS))
    check("none of the deployment's own keys or sign-ins go along",
          not any(k in e for k in W._OWN_PROVIDER), str([k for k in W._OWN_PROVIDER if k in e]))
    check("neither value of the own provider appears anywhere in that environment",
          OWN_KEY not in e.values() and OWN_LOGIN not in e.values())
    check("the two Anthropic-only request features are off there",
          e.get("DISABLE_PROMPT_CACHING") == "1" and e.get("CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS") == "1")
    check("no answer cap unless one is set for the model", "CLAUDE_CODE_MAX_OUTPUT_TOKENS" not in e)
    check("a server that does not answer is given up on after three tries, not ten",
          e.get("CLAUDE_CODE_MAX_RETRIES") == "3" and "CLAUDE_CODE_MAX_RETRIES" not in W.model_env(HAIKU))
    check("the capped model gets its cap", W.model_env(OSS).get("CLAUDE_CODE_MAX_OUTPUT_TOKENS") == "8000")
    check("the rest of the server's settings still reach the run", e.get("CHIRON_MCP_USERNAME") == "tester")

    own = W.model_env(HAIKU)
    check("one of the deployment's own models is answered as before",
          own.get("CLAUDE_CODE_USE_BEDROCK") == "1" and own.get("ANTHROPIC_API_KEY") == OWN_KEY
          and own.get("CLAUDE_CODE_OAUTH_TOKEN") == OWN_LOGIN and all(own.get(s) == HAIKU for s in W._MODEL_SLOTS))
    check("and is not pointed at the second server",
          "ANTHROPIC_BASE_URL" not in own and own.get("ANTHROPIC_AUTH_TOKEN") != TOKEN
          and "DISABLE_PROMPT_CACHING" not in own and "CLAUDE_CODE_MAX_OUTPUT_TOKENS" not in own)
    check("building an environment changes nothing for the next question",
          os.environ.get("CLAUDE_CODE_USE_BEDROCK") == "1" and os.environ.get("ANTHROPIC_API_KEY") == OWN_KEY
          and "ANTHROPIC_BASE_URL" not in os.environ)

    said = W.explain_claude_error("API Error: 401 authentication failed, please run /login", QWEN)
    check("an error from the second server is worded as that, not as a Claude login problem",
          "separate model server" in said and "Claude account" not in said and "AWS role" not in said, said[:120])
    check("the reason is kept, in one line", "401 authentication failed" in said and "\n" not in said)
    said = W.explain_claude_error("AccessDeniedException: not authorized to perform bedrock:InvokeModel", HAIKU)
    check("a Bedrock refusal keeps its own wording", "AWS role" in said and "separate model server" not in said)

    # Refusals never move anything across servers.
    check("a model on the second server has no stand-in", W.fallback_model(QWEN) is None and W.fallback_model(OSS) is None)
    W.DENIED.add(HAIKU)
    check("a refused own model is replaced by another own model",
          W.fallback_model(HAIKU) == OPUS and W.default_model() == OPUS, str(W.default_model()))
    W.DENIED.add(OPUS)
    check("with every own model refused there is no default: it never slides to the second server",
          W.default_model() is None and W.pick_model(None) is None and W.model_env(W.pick_model(None)) is None)
    check("and no stand-in for the last own model", W.fallback_model(OPUS) is None)
    check("a pick of a model on the second server still works then", W.pick_model(QWEN) == QWEN)
    W.DENIED.clear()

    # The other set-ups, each in a server of its own (the settings are read at start).
    for mode in ("nourl", "onlyserver", "capall", "off"):
        r = subprocess.run([sys.executable, __file__, mode], capture_output=True, text=True, timeout=120)
        for line in r.stdout.splitlines():
            if line.startswith(("PASS", "FAIL")):
                print(f"  [{mode}] {line}")
        check(f"set-up '{mode}' passes", r.returncode == 0, (r.stderr or "")[-160:])

elif MODE == "nourl":
    check("without an address, the second server's models are not offered", ids == [OPUS, HAIKU], str(ids))
    check("a pick of one is ignored: the default answers", W.pick_model(QWEN) == HAIKU)
    try:
        W.model_env(QWEN)
        refused = False
    except RuntimeError:
        refused = True
    check("and building a run for one is refused outright", refused)

elif MODE == "onlyserver":
    check("a list with nothing but the second server's models uses the first as default",
          W.default_model() == QWEN and W.pick_model(None) == QWEN, str(W.default_model()))
    check("there is still no stand-in across them", W.fallback_model(QWEN) is None)

elif MODE == "capall":
    check("a bare number caps every model of the second server",
          W.model_env(QWEN).get("CLAUDE_CODE_MAX_OUTPUT_TOKENS") == "6000"
          and W.model_env(OSS).get("CLAUDE_CODE_MAX_OUTPUT_TOKENS") == "6000")
    check("and none of the deployment's own", "CLAUDE_CODE_MAX_OUTPUT_TOKENS" not in W.model_env(HAIKU))

elif MODE == "off":
    check("with the settings unset, every listed model is the deployment's own",
          ids == [QWEN, OPUS, HAIKU, OSS] and not W.on_server(QWEN) and "ANTHROPIC_BASE_URL" not in W.model_env(QWEN))
    check("and the default follows the old rule", W.default_model() == HAIKU)

print("\nALL PASS" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
