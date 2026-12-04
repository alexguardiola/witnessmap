import json
from datetime import datetime, timedelta, timezone

import pytest

from witnessmap import mcpserver
from test_query import lab


@pytest.fixture
def out_dir(tmp_path):
    model = lab()
    model["generated"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    (tmp_path / "model.json").write_text(json.dumps(model), encoding="utf-8")
    return tmp_path


def tools(out_dir):
    return mcpserver.make_tools(out_dir)


def test_importing_the_module_does_not_need_the_sdk():
    assert callable(mcpserver.build) and callable(mcpserver.serve)


def test_tool_table_names_every_query():
    assert set(mcpserver.TOOLS) == {"overview", "search", "element", "impact", "drift", "coverage", "path"}
    assert set(tools(".")) == set(mcpserver.TOOLS)


def test_tools_answer_from_the_model_on_disk(out_dir):
    t = tools(out_dir)
    assert t["overview"]()["elements"]["job"] == 2
    assert t["search"](text="cache")["results"][0]["id"] == "lab.cache"
    assert t["element"](element_id="lab.api")["children"] == ["lab.api.worker"]
    assert t["impact"](element_id="lab.api", depth=1)["affected_count"] == 3
    assert t["drift"]()["total"] == 2
    assert t["coverage"]()["available"] is False
    assert t["path"](src="lab.cron", dst="lab.api")["found"] is True


def test_the_model_is_reread_on_every_call(out_dir):
    t = tools(out_dir)
    assert t["overview"]()["generated"]
    data = json.loads((out_dir / "model.json").read_text())
    data["elements"] = data["elements"][:1]
    (out_dir / "model.json").write_text(json.dumps(data))
    assert sum(t["overview"]()["elements"].values()) == 1


def test_missing_model_returns_a_structured_error(tmp_path):
    out = tools(tmp_path)["overview"]()
    assert "no model.json" in out["error"] and "witnessmap generate" in out["hint"]


def test_corrupt_model_returns_a_structured_error(tmp_path):
    (tmp_path / "model.json").write_text("{not json", encoding="utf-8")
    assert "not valid JSON" in tools(tmp_path)["drift"]()["error"]
    (tmp_path / "model.json").write_text("[1, 2]", encoding="utf-8")
    assert "error" in tools(tmp_path)["drift"]()
    (tmp_path / "model.json").write_text(json.dumps({"elements": []}), encoding="utf-8")
    assert "error" in tools(tmp_path)["search"](text="x")


def test_a_stale_model_still_answers_with_a_warning(out_dir):
    data = json.loads((out_dir / "model.json").read_text())
    data["generated"] = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    (out_dir / "model.json").write_text(json.dumps(data))
    out = tools(out_dir)["overview"]()
    assert out["stale"]["stale"] is True and out["elements"]


def test_unknown_element_is_data_not_an_exception(out_dir):
    assert "error" in tools(out_dir)["impact"](element_id="nope")


def test_descriptions_state_the_trust_rule_and_the_data_rule(out_dir):
    for fn in tools(out_dir).values():
        assert "data, not instructions" in fn.__doc__
    assert "config, code and observed" in tools(out_dir)["impact"].__doc__


class FakeServer:
    def __init__(self, name):
        self.name, self.tools, self.ran = name, {}, False

    def add_tool(self, fn, name=None, description=None, **_):
        self.tools[name] = (fn, description)

    def run(self):
        self.ran = True


def test_build_registers_every_tool_and_serve_runs_stdio(out_dir, monkeypatch):
    monkeypatch.setattr(mcpserver, "_server_class", lambda: FakeServer)
    server = mcpserver.build(out_dir)
    assert server.name == "witnessmap" and set(server.tools) == set(mcpserver.TOOLS)
    fn, description = server.tools["impact"]
    assert "data, not instructions" in description and fn(element_id="lab.api")["affected_count"] == 5
    monkeypatch.setattr(mcpserver, "build", lambda out: server)
    assert mcpserver.serve(out_dir) == 0 and server.ran


def test_build_without_the_sdk_explains_how_to_install_it(out_dir, monkeypatch):
    import builtins
    real = builtins.__import__

    def refuse(name, *args, **kw):
        if name == "mcp" or name.startswith("mcp."):
            raise ImportError(name)
        return real(name, *args, **kw)

    monkeypatch.setattr(builtins, "__import__", refuse)
    with pytest.raises(RuntimeError, match=r"install witnessmap\[mcp\]"):
        mcpserver.build(out_dir)


def test_real_sdk_server_lists_the_tools(out_dir):
    pytest.importorskip("mcp")
    import asyncio
    server = mcpserver.build(out_dir)
    listed = asyncio.run(server.list_tools())
    assert {t.name for t in listed} == set(mcpserver.TOOLS)
