#!/usr/bin/env python3
"""從安裝到換手的整條流程，在一個暫存專案依序跑過：python3 tests/dev-workflow/simulate.py [Skill 目錄]。

git 是真的，遠端是暫存區的 bare repo；CI 結論由在那個 commit 執行檢查得出；GitHub 的回應用本機 JSON 與假的 gh 代替。不連網，不碰使用者的檔。
每一步核對離開碼與輸出；全部符合才刪暫存區。"""

import datetime, hashlib, json, os, shlex, shutil, subprocess, sys, tempfile, time
from pathlib import Path
SRC = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / '.claude/skills/dev-workflow'
box = Path(os.path.realpath(tempfile.mkdtemp(prefix='devflow-sim-')))
home = box / 'home'
home.mkdir()
root = box / 'app'
MARK = '<!-- dev-workflow:coordinator -->'
env = {'HOME': str(home), 'PATH': os.environ['PATH'], 'LANG': 'en_US.UTF-8', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@example.com', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.com', 'PYTHONPYCACHEPREFIX': str(box / 'cache'), 'DEVFLOW_SESSION': 'coord-1'}
fails = []
n = 0


def sh(argv, cwd=None, e=None, stdin=''):
    return subprocess.run(list(map(str, argv)), cwd=cwd or root, env={**env, **(e or {})}, input=stdin, capture_output=True, text=True)


def git(*a, cwd=None, e=None):
    d = sh(['git', *a], cwd, e)
    assert d.returncode == 0, (a, d.stderr)
    return d.stdout.strip()


def D(what, *a, code=0, has=(), cwd=None, e=None, stdin='', quiet=False):
    global n
    n += 1
    d = sh([sys.executable, skill, *a], cwd, e, stdin)
    out = d.stdout + d.stderr
    ok = d.returncode == code and all((h in out for h in ([has] if isinstance(has, str) else has)))
    if not ok:
        fails.append(what)
    if not quiet or not ok:
        print(f"[{('OK' if ok else '不符')}] {what}：exit {d.returncode}" + (f'（預期 {code}）' if d.returncode != code else ''))
    line = next((l for l in out.splitlines() if any((h in l for h in ([has] if isinstance(has, str) else has)))), '') if has else ''
    if line:
        print('      ' + line.strip()[:170].replace(str(box), '<暫存>'))
    if not ok:
        print(out[:1500])
    return d.stdout


iso = lambda t=None: datetime.datetime.fromtimestamp(t or time.time(), datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
issues, prs, runs, cid = ({}, {}, [], [1000])


def comment(num, text, mark=False, where='issues', by='OWNER'):
    cid[0] += 1
    c = {'body': text + (f'\n\n{MARK}' if mark else ''), 'createdAt': iso(), 'authorAssociation': by, 'author': {'login': by.lower()}, 'url': f'https://github.com/o/app/{where}/{num}#issuecomment-{cid[0]}'}
    (prs if where == 'pull' else issues)[num]['comments'].append(c)
    return c['url']


def ci(sha, mode):
    """真的在那個 commit 跑 ci.py。"""
    with tempfile.TemporaryDirectory(dir=box) as t:
        tar = subprocess.run(['git', 'archive', sha], cwd=root, env=env, capture_output=True).stdout
        subprocess.run(['tar', '-x', '-C', t], input=tar)
        return 'success' if sh([sys.executable, 'ci.py', mode], t).returncode == 0 else 'failure'


def push_run(sha):
    runs.append({'databaseId': len(runs) + 1, 'headSha': sha, 'status': 'completed', 'conclusion': ci(sha, 'full'), 'headBranch': 'master'})
    return runs[-1]['conclusion']


def checks(sha):
    r = ci(sha, 'pr').upper()
    return [{'name': x, 'workflowName': 'CI', 'status': 'COMPLETED', 'conclusion': r, 'startedAt': iso(), 'detailsUrl': f'https://github.com/o/app/actions/runs/{70 + i}/job/1'} for i, x in enumerate(('required', 'pr'))]


AC = '\n'.join((f'- [ ] AC-{i}：跑測試 test_{i}' for i in (1, 2, 3)))


def issue(num, title):
    issues[num] = {'number': num, 'title': f'[任務] {title}', 'state': 'OPEN', 'url': f'https://github.com/o/app/issues/{num}', 'labels': [], 'comments': [], 'body': f'## 目標\n\n{title}\n\n## 範圍\n\n包含：a\n不做：無\n\n## 驗收條件\n\n{AC}\n\n## 依賴與注意\n\n依賴的任務／資料：無\n驗證方式：單元測試\n'}


def pr(num, inum, branch, extra=''):
    h = git('rev-parse', f'origin/{branch}')
    prs[num] = {'number': num, 'title': 'pr', 'state': 'OPEN', 'url': f'https://github.com/o/app/pull/{num}', 'labels': [], 'headRefName': branch, 'headRefOid': h, 'baseRefName': 'master', 'isDraft': False, 'mergeStateStatus': 'CLEAN', 'statusCheckRollup': checks(h), 'mergeCommit': None, 'comments': [], 'body': f'Closes #{inum}\n\n## AC 逐條結果\n\n- AC-1：`python3 ci.py pr` exit 0\n- AC-2：同一次輸出 ok\n- AC-3：同一次輸出 ok\n\n## 欄位\n\n- 會過期的記憶：無\n{extra}'}
    return h


def snap(fetched=None, code=0, quiet=True):
    f = box / 'gh'
    f.mkdir(exist_ok=True)
    a = []
    data = {'issues': [i for i in issues.values() if i['state'] == 'OPEN'], 'prs': [p for p in prs.values() if p['state'] == 'OPEN'], 'merged': [p for p in prs.values() if p['state'] == 'MERGED'], 'runs': runs}
    for k, v in data.items():
        (f / f'{k}.json').write_text(json.dumps(v))
        a += [f'--{k}', f / f'{k}.json']
    for i in issues.values():
        (f / f"t{i['number']}.json").write_text(json.dumps(i))
        a += ['--thread', f / f"t{i['number']}.json"]
    D('匯入快照', 'snapshot', 'import', *a, *(['--fetched-at', fetched] if fetched else []), code=code, quiet=quiet)


def task(num):
    f = home / f't{num}/task/task.md'
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f'# 任務 #{num}\n\n- Issue：https://github.com/o/app/issues/{num} （AC 共 3 條）\n\n## 要做的事\n\n- 改\n\n## 白名單（可改的檔）\n\n- `src/`\n\n## 驗證\n\n單元測試\n\n## 回報\n\n開工留言\n')
    return f


def hook(what, command, code, has=(), session='coord-1'):
    return D('hook ' + what, 'hook', code=code, has=has, stdin=json.dumps({'session_id': session, 'cwd': str(root), 'tool_name': 'Bash', 'tool_input': {'command': command}}))


def commit(tree, path, text, msg):
    f = Path(tree) / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)
    git('add', '-A', cwd=tree)
    git('commit', '-qm', msg, cwd=tree)


def gh_merge(num):
    """GitHub 會做的 merge commit；在另一個 clone 做，再推 bare 遠端。"""
    p = prs[num]
    c = box / 'github'
    if not c.exists():
        git('clone', '-q', str(box / 'origin.git'), str(c), cwd=box)
    git('fetch', '-q', cwd=c)
    git('checkout', '-q', '-B', 'master', 'origin/master', cwd=c)
    git('merge', '-q', '--no-ff', '-m', f'Merge pull request #{num}', p['headRefOid'], cwd=c)
    sha = git('rev-parse', 'HEAD', cwd=c)
    git('push', '-q', 'origin', 'master', cwd=c)
    git('fetch', '-q')
    p.update(state='MERGED', mergeCommit={'oid': sha})
    return sha


def update_branch(num):
    p = prs[num]
    c = box / 'github'
    b = p['headRefName']
    git('fetch', '-q', cwd=c)
    git('checkout', '-q', '-B', b, f'origin/{b}', cwd=c)
    git('merge', '-q', '--no-ff', '-m', f"Merge branch 'master' into {b}", 'origin/master', cwd=c, e={'GIT_COMMITTER_NAME': 'GitHub', 'GIT_COMMITTER_EMAIL': 'noreply@github.com'})
    git('push', '-q', 'origin', b, cwd=c)
    git('fetch', '-q')
    h = git('rev-parse', f'origin/{b}')
    p.update(headRefOid=h, statusCheckRollup=checks(h), mergeStateStatus='CLEAN')
    return h


review = lambda num, h, ok=True: comment(num, f'review：可合併，必修 0 項（head `{h}`）' if ok else f'review：必修 1 項，建議 0 項（head `{h}`）', True, 'pull')

print('== 安裝與設定')
root.mkdir()
skill = SRC / 'scripts/devflow.py'
installed = Path(D('安裝', 'install', '--dest', box / 'skills').strip())
skill = installed / 'scripts/devflow.py'
git('init', '-q', '-b', 'master')
(root / 'src').mkdir()
(root / 'src/a.py').write_text('def add(a, b):\n    return a + b\n')
(root / 'ci.py').write_text("import sys\nsys.path.insert(0, 'src')\nimport a\nassert a.add(1, 2) == 3\nif sys.argv[1] == 'full':\n    assert a.add('x', 'y') == 'xy'  # 只在主線全套跑\nprint('ok')\n")
(root / 'deploy.sh').write_text('#!/bin/sh\nset -e\ngit -C "$(dirname "$0")" rev-parse "$1^{commit}" > "$PROD/commit"\necho "$1" > "$PROD/tag"\n')
D('初始化', 'init', '--name', 'app')
cfg = root / '.devflow/workflow.json'
c = json.loads(cfg.read_text())
c.update(github_repo='o/app', governance_issue=0, dispatch={'backend': 'git', 'host_min_gb': 0}, review={'product_paths': ['src/'], 'high_risk_paths': ['ops/']}, paths={'backup_dir': '../backup'}, release={'deploy_command': ['sh', 'deploy.sh', '{tag}'], 'blocking_jobs': ['daily'], 'schema_command': ['schema']})
cfg.write_text(json.dumps(c, ensure_ascii=False))
git('add', '-A')
git('commit', '-qm', 'init')
git('clone', '-q', '--bare', '.', str(box / 'origin.git'))
git('remote', 'add', 'origin', str(box / 'origin.git'))
git('fetch', '-q')
push_run(git('rev-parse', 'HEAD'))
D('doctor', 'doctor')
D('統籌開始', 'coordinator', 'start', '--terminal', 't1')
D('第二個統籌被拒', 'coordinator', 'start', '--terminal', 't2', '--session', 'other', code=1, has='已有統籌')
T = root.parent / 'app-worktrees'

print('== 一個命令抓快照')
issue(2, '抓快照')
fake = box / 'fake-gh'
fake.write_text(f"#!{sys.executable}\nimport json, os, sys\na = sys.argv[1:]\nd = json.load(open(os.environ['GH_DATA']))\n"
                "k = 'merged' if 'merged' in a else {'issue': 'issues', 'pr': 'prs', 'run': 'runs'}[a[0]]\n"
                "sys.exit('HTTP 502') if k == os.environ.get('GH_FAIL') else print(json.dumps(d[k]))\n")
fake.chmod(0o755)
(box / 'gh.json').write_text(json.dumps({'issues': [issues[2]], 'prs': [], 'merged': [], 'runs': runs}))
ge = {'DEVFLOW_TOOL_GH': str(fake), 'GH_DATA': str(box / 'gh.json')}
D('抓快照並匯入', 'snapshot', 'fetch', e=ge, has='issues 1、prs 0、merged 0、runs 1、')
shot = home / 'app-data/logs/snapshot.json'
old = shot.read_bytes()
D('查詢失敗不換快照', 'snapshot', 'fetch', e={**ge, 'GH_FAIL': 'prs'}, code=2, has='HTTP 502')
if shot.read_bytes() != old:
    fails.append('失敗後的快照')

print('== 跑一輪並叫醒統籌')
fo = box / 'fake-orca'
fo.write_text(f"#!{sys.executable}\nimport json, os, sys\nopen(os.environ['ORCA_LOG'], 'a').write(json.dumps(sys.argv[1:]) + chr(10))\n"
              "print(json.dumps({'ok': True, 'result': {'send': {'accepted': True}, 'terminal': {'status': 'running', 'source': 'screen', 'tail': [os.environ['SCREEN']]}}}))\n")
fo.chmod(0o755)
olog = box / 'orca.log'
oe = {**ge, 'DEVFLOW_TOOL_ORCA': str(fo), 'ORCA_LOG': str(olog), 'SCREEN': 'Do you want to proceed?'}
sends = lambda: [json.loads(x) for x in olog.read_text().splitlines() if json.loads(x)[1] == 'send']
c0 = json.loads(cfg.read_text())
comment(2, '提問：選哪個')
(box / 'gh.json').write_text(json.dumps({'issues': [issues[2]], 'prs': [], 'merged': [], 'runs': runs}))
D('沒有 Orca 只印內容', 'events', 'run', e=oe, has='沒有記成已喚醒')
if olog.exists():
    fails.append('沒有 Orca 卻呼叫了 orca')
cfg.write_text(json.dumps({**c0, 'dispatch': {**c0['dispatch'], 'backend': 'orca'}}, ensure_ascii=False))
D('停在確認框就不送', 'events', 'run', e=oe, code=3, has='沒有送字：停在權限或信任確認框')
if sends():
    fails.append('停在確認框卻送了字')
oe['SCREEN'] = '❯'
D('叫醒統籌', 'events', 'run', e=oe, has='已通知到 seq')
D('同一批不再送', 'events', 'run', e=oe, has='還沒通知 0')
if len(sends()) != 1 or '選哪個' in olog.read_text():
    fails.append('送出的短訊')
chat = 'orca_session_id:11111111-2222-4333-8444-555555555555'
place = {'orcaSessionId': chat.split(':')[1], 'kind': 'chat'}
fo.write_text(f"#!{sys.executable}\nimport json, os, sys\nopen(os.environ['ORCA_LOG'], 'a').write(json.dumps(sys.argv[1:]) + chr(10))\n"
              f"place = {place!r}\nstate = os.environ['SCREEN']\n"
              "print(json.dumps({'ok': True, 'result': {'show': {**place, 'places': [{'state': state, 'mainAgentState': state}]},"
              " 'send': {'status': 'accepted', 'receipt': {**place, 'requestId': 'req-1'}}, 'wait': {'status': 'done', 'outcome': 'success'}}[sys.argv[2]]}))\n")
D('統籌改用 Orca Chat', 'coordinator', 'beat', '--terminal', chat, quiet=True)
comment(2, '提問：另一個選哪個')
(box / 'gh.json').write_text(json.dumps({'issues': [issues[2]], 'prs': [], 'merged': [], 'runs': runs}))
D('Chat 正在回合中', 'events', 'run', e={**oe, 'SCREEN': 'working'}, code=3, has='這一輪不送')
D('Chat 等使用者回答', 'events', 'run', e={**oe, 'SCREEN': 'waiting'}, code=3, has='只有使用者能處理')
D('叫醒 Chat 裡的統籌', 'events', 'run', e={**oe, 'SCREEN': 'done'}, has='回合已結束')
D('Chat 同一批不再送', 'events', 'run', e={**oe, 'SCREEN': 'done'}, has='還沒通知 0')
if len(sends()) != 2 or sends()[-1][:4] != ['agent', 'send', '--id', chat] or '選哪個' in olog.read_text():
    fails.append('送進 Chat 的短訊')
D('統籌改回 terminal', 'coordinator', 'beat', '--terminal', 't1', quiet=True)
D('GitHub 讀不到', 'events', 'run', e={**oe, 'GH_FAIL': 'prs'}, code=3, has='只看本機的承諾與 session')
cfg.write_text(json.dumps(c0, ensure_ascii=False))
D('列出事件', 'events', 'list', quiet=True)
D('處理完', 'events', 'done', json.loads((home / 'app-data/logs/events-state.json').read_text())['shown'], has='游標', quiet=True)
issues.pop(2)

print('== 主線還沒有 CI')
keep, runs[:] = (list(runs), [])
issue(3, '加 CI')
snap()
D('派工 #3', 'dispatch', 3, 'ci', '--task-file', task(3), has='還沒有 CI')
t3 = T / 'task-3-ci'
T.mkdir(exist_ok=True)
commit(t3, 'ops/ci.txt', 'x\n', '加 CI')
git('push', '-q', 'origin', 'task/3-ci', cwd=t3)
git('fetch', '-q')
h3 = pr(4, 3, 'task/3-ci')
prs[4]['labels'] = [{'name': 'independent-review'}]
snap()
D('沒有主線 CI 也要審查', 'merge-check', 4, code=1, has='沒有統籌的審查留言')
review(4, h3)
snap()
D('第一個加入 CI 的 PR', 'merge-check', 4, has='還沒有 CI')
commit(t3, '.github/workflows/ci.yml', 'name: CI\n', 'x')
git('push', '-q', 'origin', 'HEAD:refs/heads/probe', cwd=t3)
git('push', '-q', 'origin', 'origin/master:refs/heads/save')
c0 = json.loads(cfg.read_text())
cfg.write_text(json.dumps({**c0, 'base_branch': 'probe'}))
D('主線有 workflow 卻沒有 run：未查完', 'dispatch', 3, 'again', '--check', '--task-file', task(3), has='probe 的 CI 未查完')
cfg.write_text(json.dumps(c0, ensure_ascii=False))
git('worktree', 'remove', '--force', str(t3))
git('branch', '-D', 'task/3-ci')
issues.pop(3)
prs.pop(4)
shutil.rmtree(home / 't3')
runs[:] = keep

print('== 派工、審查、合併')
issue(5, '改 add')
snap()
D('派工 #5', 'dispatch', 5, 'add', '--task-file', task(5))
t5 = T / 'task-5-add'
commit(t5, 'src/a.py', 'def add(a, b):\n    return int(a) + int(b)\n', '改 add')
git('push', '-q', 'origin', 'task/5-add', cwd=t5)
git('fetch', '-q')
h = pr(9, 5, 'task/5-add')
snap()
merge = f'gh pr merge 9 --repo o/app --merge --match-head-commit {h}'
D('沒有審查', 'merge-check', 9, code=1, has='沒有統籌的審查留言')
hook('沒過關卡就合併', merge, 2, '沒有以這個 HEAD 過 merge-check')
prs[9]['comments'].append({'body': f'review：可合併，必修 0 項（head `{h}`）', 'createdAt': iso(), 'authorAssociation': 'OWNER', 'url': 'x'})
snap()
D('沒有統籌標記的審查不算', 'merge-check', 9, code=1, has='沒有統籌的審查留言')
comment(9, f'review：可合併，必修 0 項（head `{h}`）', True, 'pull', 'NONE')
snap()
D('外人貼的統籌審查不算', 'merge-check', 9, code=1, has='沒有統籌的審查留言')
unknown = {**prs[9]['comments'].pop()}
unknown.pop('authorAssociation')
prs[9]['comments'].append(unknown)
snap()
D('看不出作者的留言不判定', 'merge-check', 9, code=1, has='看不出作者身分')
prs[9]['comments'].pop()
review(9, h, False)
snap()
D('有必修', 'merge-check', 9, code=1, has='最新審查不是')
review(9, h)
commit(t5, 'src/note.txt', 'x\n', '審查後再改')
git('push', '-q', 'origin', 'task/5-add', cwd=t5)
git('fetch', '-q')
h2 = git('rev-parse', 'origin/task/5-add')
snap()
D('快照的 HEAD 落後', 'merge-check', 9, code=1, has='重新 fetch 並匯入快照')
prs[9].update(headRefOid=h2, statusCheckRollup=checks(h2))
snap()
D('審查後有新 commit', 'merge-check', 9, code=1, has='要重新審查')
review(9, h2)
snap(iso(time.time() - 3600), code=1)
D('快照過期', 'merge-check', 9, code=2, has='未查完')
ok = prs[9]['statusCheckRollup']
prs[9]['statusCheckRollup'] = [{**ok[0], 'status': 'IN_PROGRESS', 'conclusion': ''}, ok[1]]
snap()
D('CI 還在跑', 'merge-check', 9, code=1, has='required pending')
prs[9]['statusCheckRollup'] = ok
snap()
out = D('都過了', 'merge-check', 9, has='gh pr merge')
merge = next((l for l in out.splitlines() if l.startswith('gh pr merge')))
hook('用舊 HEAD 合併', merge.replace(h2, h), 2, '沒有以這個 HEAD')
hook('squash', merge.replace('--merge', '--squash'), 2, '只用 merge commit')
hook('用 API 合併', 'gh api -XPUT repos/o/app/pulls/9/merge', 2, '合併只走 gh pr merge')
hook('在主線上 git push', 'git push', 2, '只收 PR')
hook('包在 timeout 裡強推', 'timeout 5 git push --force', 2, '禁止強推')
hook('自己寫合併證據', 'echo x >> ~/app-data/logs/merge-evidence.jsonl', 2, '狀態檔')
hook('別的 session 合併', merge, 2, '只由過了 merge-check', 'other')
hook('照印的命令合併', merge, 0)

print('== 主線變紅與修復')
m = gh_merge(9)
issues[5]['state'] = 'CLOSED'
print('  主線 CI（實跑）：', push_run(m))
snap()
issues[5]['body'] = issues[5]['body'].replace('[ ]', '[x]')
snap()
D('主線紅不能結案', 'close', 5, code=1, has='先修主線，不能結案')
issue(7, '別的')
snap()
D('主線紅時派別的任務只提醒', 'dispatch', 7, 'other', '--task-file', task(7), has='CI 是紅的')
t7 = T / 'task-7-other'
commit(t7, 'src/b.py', 'B = 1\n', '加 b')
git('push', '-q', 'origin', 'task/7-other', cwd=t7)
git('fetch', '-q')
h7 = pr(11, 7, 'task/7-other')
review(11, h7)
snap()
D('主線紅不合併別的 PR', 'merge-check', 11, code=1, has='先修主線')
issues[5]['state'] = 'OPEN'
snap()
D('同一張單派修主線', 'dispatch', 5, 'add-fix', '--task-file', task(5), '--fixes-base-ci', '--allow-overlap', '修主線')
t5b = T / 'task-5-add-fix'
commit(t5b, 'src/a.py', 'def add(a, b):\n    return a + b\n', '還原 add 的行為')
git('push', '-q', 'origin', 'task/5-add-fix', cwd=t5b)
git('fetch', '-q')
h5b = pr(12, 5, 'task/5-add-fix')
review(12, h5b)
snap()
D('修主線的 PR 沒說明', 'merge-check', 12, code=1, has='先修主線')
D('修主線的 PR', 'merge-check', 12, '--fixes-base-ci', has='gh pr merge')
m2 = gh_merge(12)
issues[5]['state'] = 'CLOSED'
print('  主線 CI（實跑）：', push_run(m2))
snap()
prs[11]['mergeStateStatus'] = 'BEHIND'
snap()
D('落後主線', 'merge-check', 11, code=1, has='update-branch')
update_branch(11)
snap()
comment(11, f'review：必修 9 項（head `{h7}`）', True, 'pull', 'NONE')
snap()
D('外人的必修擋不住，update-branch 後沿用審查', 'merge-check', 11, has='沿用')
m3 = gh_merge(11)
issues[7]['state'] = 'CLOSED'
print('  主線 CI（實跑）：', push_run(m3))
snap()

print('== 結案、存證、清理')
D('弄紅主線的 PR 自己不能當結案依據', 'close', 5, '--slug', 'add', '--pr', 9, code=1, has='先修主線')
(home / 't5/out').mkdir()
(home / 't5/out/r.txt').write_text('數字\n')
prs[12]['body'] += '\n報告：t5/out/r.txt\n'
snap()
D('被引用的檔還沒存證', 'close', 5, '--slug', 'add-fix', '--pr', 12, code=1, has='SHA256SUMS')
assert (home / 't5/out/r.txt').exists()
ev = home / 'app-data/evidence/5/out'
ev.mkdir(parents=True)
shutil.copy(home / 't5/out/r.txt', ev)
S = ev.parent / 'SHA256SUMS'
S.write_text('0' * 64 + '  out/r.txt\n')
D('存證雜湊不符', 'close', 5, '--slug', 'add-fix', '--pr', 12, code=1, has='雜湊不符')
S.write_text(hashlib.sha256((ev / 'r.txt').read_bytes()).hexdigest() + '  out/r.txt\n')
(t5b / 'dirty').write_text('x')
D('worktree 有沒 commit 的改動', 'close', 5, '--slug', 'add-fix', '--pr', 12, code=1, has='沒 commit')
(t5b / 'dirty').unlink()
issues[5]['body'] = issues[5]['body'].replace('[x] AC-3', '[ ] AC-3')
snap()
D('AC 沒勾', 'close', 5, '--slug', 'add-fix', '--pr', 12, code=5, has='AC-3')
issues[5]['body'] = issues[5]['body'].replace('[ ] AC-3', '[x] AC-3')
snap()
keep = home / 'Documents'
keep.mkdir()
D('名稱看不出是這張單的目錄不刪', 'close', 5, '--slug', 'add-fix', '--pr', 12, '--extra-dir', keep, '--apply', code=1, has='看不出是 #5 的暫存')
assert keep.exists() and t5b.exists()
D('只檢查', 'close', 5, '--slug', 'add-fix', '--pr', 12, has='可以結案')
assert t5b.exists()
D('結案（修主線的分支）', 'close', 5, '--slug', 'add-fix', '--pr', 12, '--apply', has='已刪')
D('結案（原分支，以修好的 PR 為準）', 'close', 5, '--slug', 'add', '--pr', 12, '--apply', has='已刪')
issues[7]['body'] = issues[7]['body'].replace('[ ]', '[x]')
snap()
D('結案 #7', 'close', 7, '--apply', has='已刪')
left = git('worktree', 'list').splitlines()
br = git('for-each-ref', 'refs/heads', '--format=%(refname:short)')
print('  讀回：worktree', len(left), '個；branch', br, '；暫存 t5', (home / 't5').exists(), '；存證', (ev / 'r.txt').exists())
if len(left) != 1 or br != 'master' or (home / 't5').exists() or (not (ev / 'r.txt').exists()):
    fails.append('清理讀回')

print('== 防再犯')
u = comment(5, '第一次：add 型別', True)
none = box / 'none.json'
none.write_text('[]')
D('沒搜尋不判定', 'lesson', 'record', '--key', 'add 型別', '--url', u, code=1, has='未查完')
D('第一次', 'lesson', 'record', '--key', 'add 型別', '--url', u, '--search-file', none, has='第一次')
D('第二次', 'lesson', 'record', '--key', 'add 型別', '--url', comment(7, '回報：又一次', True), has='第二次')
D('還沒處理', 'lesson', 'list', code=1)
git('merge', '-q', '--ff-only', 'origin/master')
D('先紅後綠', 'lesson', 'prove', '--key', 'add 型別', '--layer', '測試', '--base', m, '--path', 'src/a.py', '--', sys.executable, 'ci.py', 'full', has=['紅（', '綠（'])
D('處理完', 'lesson', 'list')

print('== 發布與回退')
prod = box / 'prod'
prod.mkdir()
pe = {'PROD': str(prod)}


def tag(name, sha):
    git('tag', '-a', name, '-m', name, sha)
    git('push', '-q', 'origin', name)


def remote(name):
    f = box / f'rt-{name}'
    f.write_text(git('ls-remote', 'origin', f'refs/tags/{name}', f'refs/tags/{name}^{{}}') + '\n')
    return f


def status(jobs=(), schema='current', back=None):
    f = box / 'status.json'
    f.write_text(json.dumps({'at': iso(), 'running_jobs': list(jobs), 'schema': schema, **({'readback': back} if back else {})}))
    return f


def read():
    return {'tag': (prod / 'tag').read_text().strip(), 'commit': (prod / 'commit').read_text().strip()}


tag('v0.1.0', m)
D('CI 紅的 commit 不能發布', 'release', 'check', 'v0.1.0', '--remote-tag', remote('v0.1.0'), '--status', status(), code=1, has='CI 是 failure')
tag('v0.1.1', m2)
hook('沒過檢查就部署', 'sh deploy.sh v0.1.1', 2, '沒有過 release check')
D('工作在跑', 'release', 'check', 'v0.1.1', '--remote-tag', remote('v0.1.1'), '--status', status(['daily']), code=1, has='在執行')
D('schema 落後', 'release', 'check', 'v0.1.1', '--remote-tag', remote('v0.1.1'), '--status', status(schema='behind'), code=1, has='先備份')
b = box / 'backup/pre-v0.1.1-1'
b.mkdir(parents=True)
(box / 'backup/pre-old').mkdir()
(b / 'db').write_text('d')
D('備份還沒驗', 'release', 'backup-check', b.name, code=1)
(b / 'SHA256SUMS').write_text(hashlib.sha256(b'd').hexdigest() + '  db\n')
D('備份驗過', 'release', 'backup-check', b.name, has='可以刪')
hook('沒授權刪備份', f'rm -rf {box}/backup/pre-old', 2, '本人直接授權')


def deploy(name, *more):
    out = D(f"檢查 {name}{(' 回退' if more else '')}", 'release', 'check', name, *more, *([] if more else ['--remote-tag', remote(name)]), '--status', status(), has='deploy.sh')
    cmd = next((l for l in out.splitlines() if 'deploy.sh' in l))
    hook('照印的命令部署', cmd, 0)
    d = sh(shlex.split(cmd), e=pe)
    assert d.returncode == 0, d.stderr


deploy('v0.1.1')
D('讀回不符不記成功', 'release', 'record', 'v0.1.1', '--result', 'ok', '--status', status(back={'tag': 'v9', 'commit': '0'}), code=1, has='不記成功')
D('記錄', 'release', 'record', 'v0.1.1', '--result', 'ok', '--status', status(back=read()), has='現行 v0.1.1')
tag('v0.1.2', m3)
deploy('v0.1.2')
D('記錄', 'release', 'record', 'v0.1.2', '--result', 'ok', '--status', status(back=read()), has='保留前一版 v0.1.1')
hook('移動發佈 tag', 'git push origin --delete v0.1.2', 2)
D('回退到沒部署過的', 'release', 'check', 'v0.1.0', '--rollback', '--status', status(), code=1, has='只能回退到部署過的版本')
deploy('v0.1.1', '--rollback')
D('記錄回退', 'release', 'record', 'v0.1.1', '--result', 'ok', '--status', status(back=read()), has='現行 v0.1.1')

print('  讀回正式環境：', read()['tag'], read()['commit'] == m2)

print('== 授權、承諾、換手')
D('非互動授權被拒', 'authorize', 'grant', '--action', 'payment', '--target', 'x', code=1, has='本人')
D('沒授權就取用', 'authorize', 'use', '--action', 'payment', '--target', 'x', code=1, has='沒有本人直接授權')
issue(8, '之後')
u = comment(8, '統籌承諾：看一次', True)
snap()
D('登記承諾', 'commit', 'add', '--due', 'none', '--url', u, '--text', '看一次', '--wait-reason', 'source')
q = comment(8, '提問：要不要做 X')
snap()
D('事件', 'events', 'poll', has='新事件')
D('未回覆的提問', 'questions', code=1, has='#8')
comment(8, f'決定：做\n\n{q}', True)
snap()
D('已回覆', 'questions')
D('換手', 'coordinator', 'handoff', has='take-over')
D('換手後舊統籌不能寫', 'merge-check', 11, code=1, has='已寫換手標記')
D('接手', 'coordinator', 'take-over', 'coord-1', '--terminal', 't2', '--session', 'coord-2', has='未兌現的承諾 1')
done = box / 'gh/closed.json'
issue(6, '關早了')
issues[6]['state'] = 'CLOSED'  # 還有 AC 沒勾；快照沒有已關的單，只有 --closed 讀得到
done.write_text(json.dumps([{**i, 'stateReason': 'COMPLETED'} for i in issues.values() if i['state'] == 'CLOSED']))
D('讀現況頁', 'patrol', '--overview', '--closed', done, '--session', 'coord-2', code=11, has=('## 進行中的單', '## 已關但 AC 沒收齊的單', '#6 [任務] 關早了：AC-1、AC-2、AC-3 沒勾，也沒有承諾', '可派 #8'))
D('舊統籌退役', 'coordinator', 'beat', code=1, has='已換手給 coord-2')
hook('退役 session 的任何工具', 'ls', 2, '已換手')
hook('新統籌', 'ls', 0, session='coord-2')
print(f'\n{n} 次命令，不符 {len(fails)}：{fails}')
if not fails:
    shutil.rmtree(box)
sys.exit(bool(fails))
