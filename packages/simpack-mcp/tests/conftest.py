import json
import sqlite3
import sys
import zlib
from contextlib import closing
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "src"))  # Also support discovery from a monorepo root.

from simpack_mcp.config import load_profile  # noqa: E402

PAGES = [
    ("demo-fes-113-sb.htm", "113: Example coupling", "D03", "FE_113", "fluid interface"),
    ("demo-jnts-007.htm", "7: Example rail joint", "D02", "JT_007", "track joint"),
    ("demo-cnsts-001.htm", "1: Example constraint", "D02", "CT_001", "constraint"),
    ("demo-connss-031.htm", "31: Other object", "", "", "different family"),
    ("demo-jnts-031.htm", "31: Same number", "D02", "JT_031", "different family"),
    ("solver.htm", "Solver setup", "D07", "", "Integration step " * 60),
    ("other.htm", "Marker", "D01", "", "integration topology"),
]


def create_qch(path: Path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE FileNameTable(Name TEXT, Title TEXT, FileId INTEGER);
            CREATE TABLE FileDataTable(Id INTEGER PRIMARY KEY, Data BLOB);
            CREATE TABLE IndexTable(Name TEXT);
        """)
        for i, (name, title, _, _, text) in enumerate(PAGES, 1):
            raw = f"<p>{text}</p><script>neverindex()</script>".encode()
            data = zlib.compress(raw)
            if i % 2:
                data = len(raw).to_bytes(4, "big") + data
            db.execute("INSERT INTO FileNameTable VALUES (?,?,?)", (name, title, i))
            db.execute("INSERT INTO FileDataTable VALUES (?,?)", (i, data))
        db.execute("INSERT INTO FileNameTable VALUES ('broken.htm', 'Broken', 20)")
        db.execute("INSERT INTO FileDataTable VALUES (20, ?)", (b"bad",))
        db.commit()


def create_fts(path: Path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE docs(id INTEGER PRIMARY KEY, version TEXT, path TEXT, title TEXT,
                              domain TEXT, code TEXT, body TEXT);
            CREATE TABLE domains(domain TEXT, doc_id INTEGER);
            CREATE VIRTUAL TABLE docs_fts USING fts5(title,path,body,content='docs',content_rowid='id');
        """)
        for i, row in enumerate(PAGES, 1):
            db.execute("INSERT INTO docs VALUES (?,?,?,?,?,?,?)", (i, "2027", *row))
            db.execute("INSERT INTO domains VALUES (?,?)", (row[2], i))
        db.execute("INSERT INTO docs VALUES (20,'2026.5','old.htm','Earlier','D07','','integration')")
        db.execute("INSERT INTO docs_fts(docs_fts) VALUES ('rebuild')")
        db.commit()


@pytest.fixture
def config(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    (models / "最小.spck").write_text(
        "!file.version=3.14!\nversion.number = 20250100\nversion.build = 2\n"
        "! body.m ($B_fake) = 1\nbody.m ($B_one) = 2\nbody.I.tens(1,2,$B_one) = 1\n"
        "marker.pos (1, $B_one.$M_axle) = 1\njoint.from($J_axis) = $M_ignored\n"
        "force.type ($F_tip) = 1\nforce.user.file($F_tip) = 'private.dll'\n"
        "subvar.str($_rate) = 'force.type($F_fake)'\nconstr.from ($L_pin) = $M_ignored\n",
        encoding="utf-8-sig",
    )
    (models / "demo.sjs").write_text(
        "// hidden()\nfunction main(x) {\n  var text = 'thing.fake()'; /* no() */\n"
        '  if (x) model.find(x); model . find("not.a.call()");\n'
        "  var pattern = /fake()/; print(text);\n}\nmain(1);\n",
        encoding="utf-8",
    )
    docs = tmp_path / "install" / "doc"
    docs.mkdir(parents=True)
    create_qch(docs / "spckdoc.qch")
    create_fts(tmp_path / "simpack_doc_fts.sqlite")
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "demo.srt").write_text("1\n00:00:02,000 --> 00:00:03,000\n柔性体 Marker\n", encoding="utf-8")
    (notes / "index.csv").write_text("topic,chapter\nsolver,01\n", encoding="utf-8")
    (notes / "blog.md").write_text("Marker setup", encoding="utf-8")
    (notes / "skip.mp4").write_text("ignored", encoding="utf-8")
    path = tmp_path / "profile.json"
    path.write_text(
        json.dumps(
            {
                "mode": "local",
                "installations": {"2027": "install"},
                "fts": "simpack_doc_fts.sqlite",
                "allowed_roots": ["models"],
                "tutorial_roots": ["notes"],
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def profile(config):
    return load_profile(config)
