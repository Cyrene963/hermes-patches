"""Check exact counts, retained metadata and the boundary to the native archive."""

import csv
import io
import json
import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from memory_lite import manage_notes
from memory_lite.store import Store
from migration.import_archive import apply, read

PAGE = (Path(__file__).resolve().parents[1] / "migration/measure.html").read_text(
    encoding="utf-8"
)
LOGIC, UI = re.findall(r'<script id="\w+">(.*?)</script>', PAGE, re.DOTALL)
NODE = shutil.which("node")

PREAMBLE = """
const assert = require("node:assert/strict");
const spec = {id:0,date:1,group:2,metric:3,sum:4,comparison:">",threshold:"50000",start:"",end:""};
const names = {collection:"Science videos",sum:"Views",metric:"Likes",group:"Topics"};
const save = (r, s=null, n=names, when="2025-12-27") => receipt(r,n,s,"en",when);
const bad = (code, fn, row=0) => assert.throws(fn, e => e instanceof Problem && e.message===code && e.row===row);
"""


def run(source):
    if not NODE:
        pytest.skip("Install Node to run the optional offline table tests.")
    return subprocess.run(
        [NODE, "-"],
        input=LOGIC + PREAMBLE + source,
        capture_output=True,
        encoding="utf-8",
        check=True,
        timeout=20,
    ).stdout


def test_demo_exact_denominators_and_boundary():
    run("""
    for (const zh of [false,true]) {
      const table=example(zh);
      const r=measure(table,spec);
      assert.deepEqual([r.all,r.hits,r.total,r.buckets.length,r.hitGroups],[274,8,"79000000",5,5]);
      assert.deepEqual(r.buckets[0],{label:zh?"夜空":"Night sky",all:57,hits:4});
      assert.equal(measure(table,{...spec,comparison:">="}).hits,9);
      assert.equal(measure(table,{...spec,threshold:"130000"}).hits,0);
      assert.equal(measure(table,{...spec,threshold:"130000",comparison:">="}).hits,1);
      const empty=measure(table,{...spec,threshold:"130000"});
      assert.doesNotMatch(save(empty,0).excerpt,/0\\/0/);
      const same=measure(table,{...spec,sum:3});
      const total=table.data.reduce((s,r)=>s+BigInt(r[3]),0n);
      assert.equal(same.total,String(total));
      assert.equal(same.hits,r.hits);
      assert.ok(save(same,0,{...names,sum:"Likes"}).excerpt.includes("Likes total "+total));
    }
    """)
    assert "demo || !prepared" in UI and 'get("agree").disabled = demo' in UI
    assert "pending !== ticket" in UI


def test_row_validation_precedes_filters_and_group_identity_is_not_a_substring():
    run(r"""
    const t=parseTable('\ufeffid,date,person,n,sum\r\n1,2024-01-01,A,0,9\r\n2,2024-02-29,é,5,1\r\n3,2024-02-29,É,6,2\r\n4,2024-02-29,e\u0301,6,3\r\n',",");
    const s={...spec,threshold:"5",start:"2024-02-29",end:"2024-02-29"};
    const r=measure(t,s);
    assert.deepEqual([r.size,r.all,r.hits,r.total,r.buckets.length,r.hitGroups],[4,3,2,"6",2,2]);
    assert.deepEqual(r.buckets[0],{label:"é",all:2,hits:1});
    const distinct=measure(t,{...s,metric:null,sum:null});
    assert.equal(distinct.hits,3);
    assert.equal(distinct.total,null);
    assert.doesNotMatch(save(distinct).excerpt,/qualifying/);
    bad("columns",()=>measure(t,{...s,id:null}));
    bad("columns",()=>measure(t,{...s,metric:1}));
    bad("columns",()=>measure(t,{...s,sum:-1}));
    bad("range",()=>measure(t,{...s,end:"2024-01-01"}));
    bad("range",()=>measure(t,{...s,date:null}));
    bad("day",()=>measure(t,{...s,end:"2025-02-29"}));
    bad("empty",()=>measure(t,{...s,start:"2024-05-01",end:""}));
    bad("operator",()=>measure(t,{...s,comparison:"<"}));
    for(const [index,input,code,row] of [[0,"2","identity",3],[0,"","identity",2],[0," x","identity",2],
       [1,"2024-02-31","day",2],[1,"2024-02-1","day",2],[2,"","category",2],[2,"x\u202e","category",2],
       [3,"NaN","number",2],[4,"-1","number",2]]) {
      const previous=t.data[0][index];
      t.data[0][index]=input;
      bad(code,()=>measure(t,s),row);
      t.data[0][index]=previous;
    }
    t.data[0][0]="A\u0301";t.data[1][0]="Á";
    bad("identity",()=>measure(t,s),3);
    """)


def test_exact_integer_arithmetic_and_export_are_separate():
    run("""
    for(const x of ["", "01"," 1","1 ", "0.0","12e3","10k","1,000","0xf","+1","1".repeat(26)]) {
      bad("number",()=>natural(x));
    }
    const tab=example(true);
    tab.data[0][4]="9007199254740993";
    const count=measure(tab,spec);
    assert.equal(count.total,String(9007199254740993n+79000000n-288322n));
    bad("sensitive",()=>save(count));
    const regular=measure(example(false),spec);
    bad("future",()=>save(regular,null,names,"2025-09-30"));
    bad("category",()=>save(regular,17));
    bad("alias",()=>save(regular,null,{...names,metric:"views"}));
    for (const label of ["","<b>","\\nNO","foo / test","x".repeat(33),"abc\\u202d"]) {
       bad("title",()=>save(regular,null,{...names,sum:label}));
    }
    bad("sensitive",()=>save(regular,null,{...names,sum:"Cookie"}));
    const long="文".repeat(31);
    bad("long",()=>save(regular,0,{collection:long+"a",sum:long+"b",metric:long+"c",group:long+"d"}));
    """)


def test_delimiters_duplicate_headers_and_bounds():
    run(r"""
    for(const [raw,key,n] of [
      ["","empty",0],["ID\n","empty",0],["x,x\n2,3","header",1],["é,e\u0301\n1,2","header",1],
      ["id,\n1,2","header",1],["a,b\n1","width",2],["a,b\n1,2\n\n","width",3],
      ['a,b\n"k" x,2',"format",2],['a\nk"q',"format",2],['a\n"x\nx',"format",2],
      ["a\n1\u0000","format",2],["a\n"+"x".repeat(4097),"size",2],
      ["a\n"+"x\n".repeat(100001),"size",0],[Array(33).fill("id").join(","),"size",0]
    ]) bad(key,()=>parseTable(raw,","),n);
    bad("format",()=>parseTable("a\n1",";"));
    const csv='id,value\r\n1,"a, ""b""\nc"\n2,""\n3,';
    assert.deepEqual(parseTable(csv,",").data,[["1",'a, "b"\nc'],["2",""],["3",""]]);
    """)


@pytest.mark.parametrize("delimiter", [",", "\t"])
def test_quoted_tables_match_a_separate_csv_writer(delimiter):
    rng = random.Random(71389)
    alphabet = list('abcdef 01,"é中\r\n\tΩ')
    rows = [
        [str(i), "".join(rng.choices(alphabet, k=rng.randint(0, 45)))]
        for i in range(450)
    ]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=delimiter)
    writer.writerow(("id", "ignored"))
    writer.writerows(rows)
    parsed = run(
        f"console.log(JSON.stringify(parseTable({json.dumps(stream.getvalue())},"
        f"{json.dumps(delimiter)}).data))"
    )
    assert json.loads(parsed) == rows


def test_no_raw_ids_or_groups_exported_and_one_record_revocable(tmp_path):
    quote = run("""
      const t=example(false);
      t.headers[4]="HEADER_NOT_A_LABEL";
      t.data[0][0]="PERSON_984";
      t.data[271][2]="Group not selected";
      const r=measure(t,spec);
      const noGroup=save(r);
      assert.doesNotMatch(noGroup.excerpt,/Night sky|Tides/);
      console.log(JSON.stringify(save(r,0)));
    """)
    entry = json.loads(quote)
    assert all(
        value not in quote
        for value in ("HEADER_NOT_A_LABEL", "PERSON_984", "Group not selected", "Tides")
    )
    assert entry["excerpt"] == entry["original"]
    assert all(
        v in entry["original"]
        for v in ("8/274", "Night sky", "4/8", "57/274", "79000000")
    )
    path = tmp_path / "summary.jsonl"
    path.write_text(quote, encoding="utf-8")
    store = Store(tmp_path / "test", language="en")
    digest, _ = read(path, "stats")
    assert apply(store, path, "stats", digest) == (1, 1, 0)
    assert entry["original"] in manage_notes(store, "source d1")
    assert "Withdrawn" in manage_notes(store, "forget d1")
    assert entry["original"] not in manage_notes(store, "source d1")
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 0


def test_published_creator_snapshot_matches_the_exact_table():
    actual = run("""
    const namesZh={collection:"科普视频",metric:"点赞数",sum:"播放量",group:"题材"};
    console.log(JSON.stringify(receipt(measure(example(true),spec),namesZh,0,"zh","2025-10-02")));
    """)
    path = Path(__file__).resolve().parents[1] / "examples/creator-snapshot.jsonl"
    assert json.loads(actual) == json.loads(path.read_bytes())
