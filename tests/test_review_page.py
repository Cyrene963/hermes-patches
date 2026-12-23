"""Offline quote selection. Use Node in development only. Real exports never enter tests."""

import base64
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from memory_lite import archive
from memory_lite.store import Store
from migration.import_archive import apply, read

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "migration/review.html").read_text(encoding="utf-8")
SCRIPTS = re.findall(r'<script id="(\w+)">(.*?)</script>', PAGE, re.DOTALL)
NODE = shutil.which("node")


def run(checks):
    if not NODE:
        pytest.skip("Install Node to run the optional browser logic tests.")
    assert SCRIPTS[0][0] == "records"
    result = subprocess.run(
        [NODE, "-"],
        input=SCRIPTS[0][1]
        + "\nconst assert = require('node:assert/strict')\n"
        + checks,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=True,
    )
    return result.stdout


@pytest.mark.parametrize(
    "file,script", [("review", "records"), ("measure", "calculations")]
)
def test_frontend_is_self_contained_and_pins_the_two_scripts(file, script):
    page = (ROOT / "migration" / (file + ".html")).read_text(encoding="utf-8")
    scripts = re.findall(r'<script id="(\w+)">(.*?)</script>', page, re.DOTALL)
    assert [s[0] for s in scripts] == [script, "interface"]
    assert page.count("<script") == 2
    pins = [
        "sha256-" + base64.b64encode(hashlib.sha256(js.encode()).digest()).decode()
        for _, js in scripts
    ]
    assert re.findall(r"'(sha256-[^']+)'", page) == pins
    assert "script-src " + " ".join(f"'{p}'" for p in pins) + ";" in page
    for key in ("default-src", "connect-src", "base-uri", "form-action", "object-src"):
        assert f"{key} 'none'" in page
    for token in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
        "sendBeacon",
        "localStorage",
        "sessionStorage",
        "indexedDB",
        "document.cookie",
        "serviceWorker",
        "http://",
        "https://",
    ):
        assert token not in page
    assert 'type="file"' in page
    assert re.search(r'<button[^>]*id="download"[^>]* disabled\b', page)
    assert 'type="checkbox"' in page and "pagehide" in page


def test_menus_cover_both_interfaces_and_only_supported_journal_entries():
    from memory_lite.decisions import KINDS

    app = dict(SCRIPTS)["interface"]
    labels, _ = json.JSONDecoder().raw_decode(app.split("const strings = ", 1)[1])
    assert all(len(v) == 2 and all(v) for v in labels.values())
    assert set(re.findall('data-i="([^"]+)"', PAGE)) <= labels.keys()
    assert set(re.findall(r"tr\('(\w+)'\)", app)) <= labels.keys()
    kinds = re.search(r"const kinds = \[(.*?)\]", dict(SCRIPTS)["records"]).group(1)
    assert set(re.findall("'(\\w+)'", kinds)) == set(KINDS) - {"correction"}
    assert set(KINDS) - {"correction"} <= labels.keys()


def test_active_branch_only_with_failed_closed_paths_and_hidden_nodes():
    run(r"""
function msg(text,role='user',metadata={}) {
  return {content:{content_type:'text',parts:[text]},recipient:'all',
          create_time:1735689600,author:{role},metadata}
}
const mapping={
  a:{parent:null,message:null}, b:{parent:'a',message:msg('removed version')},
  c:{parent:'a',message:msg('draft','assistant')},
  d:{parent:'c',message:msg('我的提问')},
  e:{parent:'d',message:msg('hidden','user',{is_visually_hidden_from_conversation:true})},
  f:{parent:'e',message:msg('context','user',{user_context_message_data:{}})},
  g:{parent:'f',message:msg('file','user',{attachments:[{}]})},
  h:{parent:'g',message:msg('tool','tool')},
  i:{parent:'h',message:msg({text:'object'})},
  j:{parent:'i',message:msg('返信')},
  k:{parent:'j',message:{...msg('tool call'),recipient:'other'}},
  l:{parent:'k',message:msg('metadata','user',{is_user_system_message:true})},
  m:{parent:'l',message:msg('system','system')},
}
const thread={current_node:'m',mapping}
const bad=[
  {...thread,current_node:'missing'},
  {...thread,current_node:'__proto__'},
  {...thread,mapping:{...mapping,f:{parent:'g',message:msg('cycle')}}},
  {...thread,mapping:{...mapping,a:{id:'mismatch',parent:null}}},
  {mapping},
]
for(const t of bad) assert.throws(()=>review.read(JSON.stringify(t),'json'),/branch/)
const result=review.read(JSON.stringify([...bad,thread]),'json')
assert.equal(result.stats.damaged,bad.length)
assert.equal(result.stats.skipped,9)
assert.equal(result.format,'ChatGPT')
assert.deepEqual(result.items,[
  {id:'C6.M3.P1',text:'我的提问',when:'2025-01-01'},
  {id:'C6.M9.P1',text:'返信',when:'2025-01-01'}
])
assert.deepEqual(review.read(JSON.stringify(thread),'json').items.map(x=>x.text),['我的提问','返信'])
""")


def test_telegram_sender_required_and_narrow_text_scope():
    run(r"""
const self='425000000012345'
const me={type:'message',from_id:'user'+self,text:'لدي دفتر',date_unixtime:'1735689600'}
const list=[me,{...me,from_id:'user999'},{...me,from_id:self},{...me,type:'service'},
  ...['forwarded_from','forwarded_from_id','via_bot','saved_from','media_type','photo',
      'file','poll','quote','reply_to_peer_id','contact_information','location_information']
    .map(k=>({...me,[k]:null})),
  {...me,text:[{type:'blockquote',text:'quoted'}]},
  {...me,text_entities:[{type:'mention',text:'third party'}]},
  {...me,text_entities:[{type:'plain',text:'mismatch'}]},
  {...me,text:['ça ',{type:'bold',text:'va'}],
     text_entities:[{type:'plain',text:'ça '},{type:'bold',text:'va'}]}]
const dm={type:'personal_chat',messages:list}
const plain=JSON.stringify(dm)
assert.throws(()=>review.read(plain,'json'),/needSelf/)
for(const bad of ['0','1e2','1.2','user123',' -1','+7','012345','9999999999999999'])
  assert.throws(()=>review.read(plain,'json',bad),/badSelf/)
assert.deepEqual(review.read(plain,'json','42').items,[])
assert.deepEqual(review.read(plain,'json',self).items.map(x=>x.text),[me.text,'ça va'])
const full={personal_information:{user_id:Number(self)},chats:{list:[dm,
  ...['public_supergroup','private_group','private_channel','bot_chat','saved_messages']
    .map(type=>({type,messages:[me]}))]}}
assert.equal(review.read(JSON.stringify(full),'json').items.length,4)
assert.throws(()=>review.read(JSON.stringify(full),'json','52'),/badSelf/)
full.personal_information.user_id='bad'
assert.throws(()=>review.read(JSON.stringify(full),'json',self),/badSelf/)
""")


def test_untrusted_content_languages_and_limits():
    run(r"""
const raw='\nमेरी पसंद\r\n\r\na\u200cb\r<img onerror=alert(1)>'
const notes=review.read(raw,'md')
assert.deepEqual(notes.items.map(x=>x.id),['L2','L4','L5'])
assert.deepEqual(notes.items.map(x=>x.text),['मेरी पसंद','a\u200cb','<img onerror=alert(1)>'])
for(const ext of ['html','csv','zip','jsonl','json'])
  assert.throws(()=>review.read(raw,ext),/format/)
assert.throws(()=>review.read('[{"mapping":{}}]','txt'),/plainJSON/)
assert.equal(review.read('x'.repeat(131073),'txt').stats.oversize,1)
assert.throws(()=>review.read('a\n'.repeat(100001),'txt'),/many/)
assert.equal(review.usable('明'.repeat(160)),'')
assert.equal(review.usable('明'.repeat(161)),'long')
assert.equal(review.usable('س\u200cع'),'')
assert.equal(review.usable('👩‍💻'),'')
assert.equal(review.usable('\u200d\u200c'),'empty')
for(const c of ['\n','\r','\t','\u202e','\u2028','\u2029','\x00','\udc00','\ue001'])
  assert.equal(review.usable('safe'+c+'unsafe'),'single')
for(const d of ['2025-02-29','25-01-01','2000-01-0','9999-02-01','0000-01-01',''])
  assert(!review.date(d))
assert(review.date('2024-02-29'))
""")


def test_excerpts_are_exact_linked_deduplicated_and_rechecked():
    run(r"""
const a={id:'A',text:'CAFÉ\nPRIVATE TAIL'}, b={id:'B',text:'cafe\u0301'}
const d='2024-03-02', e='2024-03-01', g=new Map()
const records=new Map([['A',a],['B',b]])
assert.throws(()=>review.make(a,'invented',d,'choice','',g),/source/)
assert.throws(()=>review.make(a,'CAFÉ','','choice','',g),/date/)
assert.throws(()=>review.make(a,'CAFÉ',d,'correction','',g),/format/)
assert.throws(()=>review.make(a,'CAFÉ',d,'outcome','',g),/parent/)
assert.equal(review.make(a,'CAFÉ','','','',g).dated,'')
g.set('A',review.make(a,'CAFÉ',d,'criterion','',g))
assert.throws(()=>review.make(b,b.text,e,'counterexample','A',g),/parent/)
for(const role of ['outcome','advice','fact','choice','episode','criterion',''])
  assert.throws(()=>review.make(b,b.text,d,role,'A',g),/parent/)
g.set('B',review.make(b,b.text,d,'counterexample','A',g))
assert.throws(()=>review.dump(g,records),/duplicate/)
g.delete('B')
assert(!review.dump(g,records).includes('PRIVATE'))
g.get('A').original='unrelated'
assert.throws(()=>review.dump(g,records),/source/)
g.get('A').original='CAFÉ'
a.text='changed'
assert.throws(()=>review.dump(g,records),/source/)
""")


def test_reviewed_sample_round_trip_and_withdrawal(tmp_path):
    app = dict(SCRIPTS)["interface"]
    sample, _ = json.JSONDecoder().raw_decode(app.split("const sample = ", 1)[1])
    selected = run(
        "const sample = "
        + json.dumps(sample)
        + "\n"
        + r"""
const roles=['choice','outcome','counterexample','advice'], group=new Map()
const source=new Map(sample.map(x=>[x.id,x]))
roles.forEach((role,i)=>{
  const item=sample[i]
  group.set(item.id, review.make(item,item.text,item.when,role,i===1||i===2?'S1':'',group))
})
process.stdout.write(review.dump(group,source))
"""
    )
    exported = tmp_path / "review.jsonl"
    exported.write_text(selected, encoding="utf8")
    source = (ROOT / "examples/decision-journal.jsonl").read_text(encoding="utf8")
    for current, expected in zip(
        selected.splitlines(), source.splitlines(), strict=True
    ):
        got, want = json.loads(current), json.loads(expected)
        for k in ("speaker", "dated", "excerpt", "original", "kind"):
            assert got[k] == want[k]
    check_import(exported, tmp_path / "demo")


def check_import(path, home):
    roles = {}
    receipt, counts = read(path, "Review", annotations=roles)
    assert counts["owner"] == 4 and sum(counts.values()) == 4
    assert roles == {
        "choice": 1,
        "outcome": 1,
        "counterexample": 1,
        "advice": 1,
        "links": 2,
    }
    db = Store(home)
    source, added, skipped = apply(db, path, "Review", receipt)
    assert (added, skipped) == (4, 0)
    with db.connect(write=True) as conn:
        assert [
            tuple(r)
            for r in conn.execute("SELECT kind,parent FROM decisions ORDER BY id")
        ] == [("choice", None), ("outcome", 1), ("counterexample", 1), ("advice", None)]
        # Stand in for an offline encoder and check the withdrawal trigger on populated rows.
        conn.execute(
            "INSERT INTO archive_vectors SELECT id,'fixture',x'01',x'02' FROM documents"
        )
        assert (
            conn.execute("SELECT count(*) FROM archive_vectors").fetchone()[0] == added
        )
        archive.withdraw(conn, "a", source)
    with db.connect() as conn:
        for table in ("documents", "archive_vectors", "decisions"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
