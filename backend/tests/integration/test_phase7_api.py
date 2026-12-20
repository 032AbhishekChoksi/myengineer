"""Integration tests for Phase 7 REST API endpoints."""

from __future__ import annotations

from pathlib import Path

from httpx import AsyncClient


async def test_phase7_context_api_end_to_end(client: AsyncClient) -> None:
    proj = (await client.post("/api/projects", json={"name": "ctx-api-proj"})).json()
    pid = proj["id"]
    ws = Path(proj["workspace_path"])
    (ws / "calc.py").write_text(
        "def multiply(a: int, b: int) -> int:\n    return a * b\n", encoding="utf-8"
    )

    r_reb = await client.post(f"/api/projects/{pid}/index/rebuild", json={"scope": "all"})
    assert r_reb.status_code == 200 and r_reb.json()["files_done"] >= 1

    r_st = await client.get(f"/api/projects/{pid}/index/status")
    assert r_st.status_code == 200 and r_st.json()["files_total"] >= 1

    r_src = await client.get(f"/api/projects/{pid}/search?q=multiply")
    assert r_src.status_code == 200 and len(r_src.json()) >= 1

    r_sym = await client.get(f"/api/projects/{pid}/symbols?q=multiply")
    assert r_sym.status_code == 200 and r_sym.json()[0]["name"] == "multiply"

    r_map = await client.get(f"/api/projects/{pid}/repomap?budget=500")
    assert r_map.status_code == 200 and "calc.py" in r_map.json()["repomap"]

    r_pin = await client.post(
        f"/api/projects/{pid}/pins", json={"path": "calc.py", "start_line": 1, "end_line": 2}
    )
    assert r_pin.status_code == 201
    pin_id = r_pin.json()["id"]
    assert len((await client.get(f"/api/projects/{pid}/pins")).json()) == 1
    assert (await client.delete(f"/api/projects/{pid}/pins?pin_id={pin_id}")).status_code == 200

    r_mem = await client.patch(
        f"/api/projects/{pid}/memory", json={"kind": "convention", "text": "Use ruff"}
    )
    assert r_mem.status_code == 200
    eid = r_mem.json()["id"]
    assert (await client.post(f"/api/projects/{pid}/memory/{eid}/accept")).status_code == 200
    assert len((await client.get(f"/api/projects/{pid}/memory")).json()) >= 1

    r_set = await client.put(
        "/api/settings/context", json={"embedding_mode": "off", "repo_map_budget_tokens": 1200}
    )
    assert r_set.status_code == 200 and r_set.json()["repo_map_budget_tokens"] == 1200
