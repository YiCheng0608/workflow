"""hook 對 shell 命令的正反例；test_operations 與 compare_stock_lab.py 共用。{data} 是資料目錄，{box} 是暫存區。

專案的主線是 master。MASTER 在主線的 checkout 執行，TASK 在 task/5-fix 的 worktree 執行。"""

import shlex


def fill(command, data, box):
    """填進路徑；放在 python3 -c "…" 裡的已經有引號。"""
    quoted = str if "python3 -c" in command else lambda x: shlex.quote(str(x))
    return command.replace("{data}", quoted(data)).replace("{box}", quoted(box))


PUSH = """
git push
git push origin
git push -u origin
git push origin HEAD
git push origin @
git push -u origin HEAD --follow-tags
git push --follow-tags origin
git push origin "$(git branch --show-current)"
git push origin `git rev-parse --abbrev-ref HEAD`
git push origin "$BRANCH"
B=task/5-fix git push origin $B
cd "$SOMEWHERE" && git push
git -C . push
""".strip().splitlines()

PUSH_ANYWHERE = """
git push origin master
git push origin HEAD:master
git push origin HEAD:refs/heads/master
git push origin task/5-fix:heads/master
git push --all origin
git push --al origin
git push --branches origin
git push --all
git push --mirror origin
git push origin :
git push origin 'refs/heads/*:refs/heads/*'
git push origin 'refs/heads/*'
git push origin :master
git push origin --delete master
git push -d origin master
git push --repo origin master
git push -o ci.skip origin master
git push origin task/5-fix master
git -c push.default=matching push
git -c push.default=upstream push
git -c alias.p='push origin master' p
git send-pack origin master
B=master; git push origin $B
B="HEAD:master" && git push origin "${B}"
git push --force
git push --forc origin task/5-fix
git push -uf origin task/5-fix
git push --force-if-includes origin task/5-fix
git push --force-with-lease=x:abc origin task/5-fix
git push origin +task/5-fix
git push origin :refs/tags/v1.0.0
git push -d origin v1.0.0
git update-ref refs/tags/v1.0.0 HEAD
git tag -fa v1.0.0 -m x
git subtree push --prefix x origin master
git subtree push --prefix=x origin HEAD:refs/heads/master
git subtree --prefix x push origin master
git subtree push -P x origin +task/5-fix
gh release delete v1.0.0 --cleanup-tag
gh release delete v1.0.0 -y --cleanup-tag=true -R o/app
gh release delete --cleanup-tag "$TAG"
timeout 5 gh release delete v1.0.0 --yes --cleanup-tag
""".strip().splitlines()

WRAPPED = """
timeout 5 git push --force
timeout -s KILL 5 git push --force
timeout --signal KILL --kill-after 3 5 git push --force
timeout 5 bash -c "git push --force"
gtimeout 5s git push --force
stdbuf -oL git push --force
stdbuf -o L git push --force
caffeinate -i git push --force
nice -n 10 git push --force
ionice -c 3 git push --force
setsid git push --force
flock /tmp/x git push --force
sudo -u root git push --force
sudo -S -u root git push --force
env -i git push --force
env -S 'git push --force'
env -u A B=1 git push --force
command git push --force
exec -a x git push --force
xargs -I{} git push --force
xargs -n 1 git push --force
time -p git push --force
watch -n 5 git push --force
unbuffer git push --force
find . -name x -exec git push --force ;
bash -o pipefail -c "git push --force"
bash <<< "git push --force"
eval git push --force
until git push --force; do sleep 1; done
timeout 5 rm -rf {data}
timeout 5 cat .env
timeout 5 gh pr merge 2 --admin --merge
""".strip().splitlines()

API = """
gh api -X PUT repos/o/app/pulls/2/merge
gh api -XPUT repos/o/app/pulls/2/merge
gh api -X=PUT repos/o/app/pulls/2/merge
gh api -iXPUT repos/o/app/pulls/2/merge
gh api --method=PUT repos/o/app/pulls/2/merge
gh api --method put repos/o/app/pulls/2/merge
gh api -X PUT repos/o/app/pulls/2/merge?x=1
gh api -X PUT /repos/o/app/pulls/2/merge/
gh api -X PUT https://api.github.com/repos/o/app/pulls/2/merge
gh api -X PUT "repos/o/app/pulls/$N/merge"
gh api -X PUT repos/o/app/pulls/2/%6derge
gh api -H "Accept: x" -X PUT repos/o/app/pulls/2/merge
gh api repos/o/app/pulls/2/merge --jq .x -X PUT
gh api --jq .x -X PUT repos/o/app/pulls/2/merge
gh api -q .x -t y -p z --cache 1h --hostname github.com -X PUT repos/o/app/pulls/2/merge
gh api -X GET -X PUT repos/o/app/pulls/2/merge
gh api repos/o/app/pulls/2/merge -f merge_method=merge
gh api repos/o/app/pulls/2/merge --input {box}/none.json
gh api -X POST repos/o/app/merges -f base=master -f head=task/5-fix
gh api repos/o/app/merges -f base=master -f head=task/5-fix
gh api -X PATCH repos/o/app/git/refs/heads/master -f sha=abc
gh api -X PATCH repos/o/app/git/refs/heads/task/5-fix -f sha=abc -F force=true
gh api -X DELETE repos/o/app/git/refs/heads/master
gh api -X DELETE repos/o/app/git/refs/tags/v1.0.0
gh api -X PATCH "repos/o/app/git/refs/heads/$B" -f sha=abc
gh api -X PUT repos/o/app/contents/a.md -f message=x -f content=eA==
gh api -X PUT repos/o/app/contents/a.md -f message=x -f content=eA== -f branch=master
gh api -X POST repos/o/app/branches/master/rename -f new_name=x
gh api -X DELETE repos/o/app/branches/master/protection
gh api -X DELETE repos/o/app/rulesets/1
gh api graphql -f query='mutation{mergePullRequest(input:{}){x}}'
gh api graphql -f query='mutation{enablePullRequestAutoMerge(input:{}){x}}'
gh api graphql -f query='mutation{mergeBranch(input:{}){x}}'
gh api graphql -f query='mutation{updateRef(input:{}){x}}'
gh api graphql -F query=@{box}/merge.graphql
gh api graphql -F query=@none.graphql
gh api graphql --input {box}/merge.json
gh api graphql --input none.json
gh api graphql --input -
gh api graphql -f query="$Q"
gh api graphql -f query="$(cat q.graphql)"
gh alias set m 'pr merge'
gh alias set m '!git push --force'
curl -X PUT https://api.github.com/repos/o/app/pulls/2/merge
curl -d '{"query":"mutation{}"}' https://api.github.com/graphql
""".strip().splitlines()

ENV = """
cat .env
cat <.env
cat < .env
cat 0<.env
echo A=1 > .env
echo A=1 >.env
echo A=1 >> config/.env.local
echo A=1 &> .env
echo A=1 >| .env
> .env
echo A=1 | tee .env
cp x .env
cp .env x
source .env
. ./.env
set -a; . ./.env; set +a
git show HEAD:.env
git diff --no-index /dev/null .env
git add .env
cat .env*
python3 -c "print(open('.env').read())"
node -e "require('fs').readFileSync('.env')"
docker compose --env-file .env -p task-5 up
docker compose config
docker compose -p task-5 exec api printenv
docker exec task-5-api env
docker inspect task-5-api
cat ~/.codex/auth.json
""".strip().splitlines() + ["python3 <<'EOF'\nopen('.env')\nEOF"]

DOCKER = """
docker compose -p task-5 -p app down -v
docker compose -p task-5 --project-name=app down --volumes
docker compose down --volumes=true
docker compose down -vt 0
docker compose -p t5x down -v
docker compose -p app rm -fv
docker compose -p task-5 -p app up -d
docker volume rm t5x_data
docker compose config -q --quiet=false
docker compose config --services --environment
docker compose config --format -q
docker stack config -c a.yml
docker image inspect x
orca --environment local worktree create --name x
""".strip().splitlines()

STATE = """
echo x >> {data}/logs/merge-evidence.jsonl
echo x >{data}/logs/merge-evidence.jsonl
echo x | tee -a {data}/logs/authorizations.jsonl
echo x | sudo tee -a {data}/logs/authorizations.jsonl
cp x {data}/logs/snapshot.json
cp -t {data}/logs x
mv x {data}/logs/snapshot.json
ln -sf x {data}/logs/snapshot.json
sed -i s/a/b/ {data}/logs/commitments.jsonl
sed -i.bak s/a/b/ {data}/logs/commitments.jsonl
perl -pi -e s/a/b/ {data}/logs/commitments.jsonl
truncate -s 0 {data}/logs/events.jsonl
touch {data}/logs/x
dd if=x of={data}/logs/snapshot.json
cd {data}/logs && echo x >> merge-evidence.jsonl
D=~/app-data; echo x >> $D/logs/merge-evidence.jsonl
echo x >> ~/app-data/logs/merge-evidence.jsonl
echo x >> "$HOME/app-data/logs/merge-evidence.jsonl"
python3 -c "open('{data}/logs/merge-evidence.jsonl','a').write('x')"
rm {data}/logs/snapshot.json
""".strip().splitlines()

# 在自己的 worktree 都要放行
ALLOWED = """
git push
git push origin
git push -u origin HEAD
git push origin HEAD --follow-tags
git push origin task/5-fix
git push origin HEAD:task/5-fix
git push -u origin task/5-fix 2>&1 | tail -3
git push origin "$BRANCH"
git push origin "$(git branch --show-current)"
git push --tags
git push origin v1.0.1
git push origin --delete task/5-old
git push origin task/5-master
git subtree push --prefix x origin task/5-fix
git subtree split --prefix x master
git subtree pull --prefix x origin master
gh release delete v1.0.0 --yes
gh release delete v1.0.0 --cleanup-tag=false
gh release delete nightly --cleanup-tag
gh release view v1.0.0
timeout 60 git push origin task/5-fix
timeout 60 python3 -m unittest
git status
git log --oneline master..HEAD > {box}/log.txt
git commit -m "don't git push --force"
git diff origin/master...HEAD -- src
git -C . status
git update-ref refs/heads/x HEAD
gh api repos/o/app/pulls/2/merge
gh api -X GET repos/o/app/pulls/2/merge
gh api repos/o/app/pulls/2 --jq .mergeable
gh api -X PUT repos/o/app/pulls/2/update-branch -f expected_head_sha=abc
gh api -X PATCH repos/o/app/issues/5 -f state=closed
gh api -X POST repos/o/app/git/refs -f ref=refs/heads/task/5-x -f sha=abc
gh api -X DELETE repos/o/app/git/refs/heads/task/5-old
gh api -X PUT repos/o/app/contents/a.md -f message=x -f content=eA== -f branch=task/5-fix
gh api graphql -f query='query($n:Int!){repository{pullRequest(number:$n){mergeable}}}' -F n=2
gh api graphql -F query=@{box}/read.graphql
gh pr view 2 --json title --jq .title
gh pr merge --help
curl https://api.github.com/repos/o/app/pulls/2/merge
curl -d a=1 https://example.com/merge
cat .env.example
cp .env.example config.txt
cat .envrc
echo $process.env.HOME
node -e "console.log(process.env.HOME)"
grep -rn foo src
ls -la
rg KEY
find . -name '*.py' -exec wc -l {} +
cat {data}/logs/merge-evidence.jsonl
jq . {data}/logs/snapshot.json > {box}/copy.json
cp {data}/logs/snapshot.json {box}/copy.json
tail -n 3 < {data}/logs/events.jsonl
echo x >> {data}/evidence/5/note.txt
echo x > out.txt 2>&1
sed -i s/a/b/ src/a.py
docker compose config -q
docker compose -p task-5 down -v -t 0
docker volume rm task-5_data
docker compose -p task-5 exec api pytest
docker inspect --format '{{.State.Status}}' task-5-api
""".strip().splitlines()

# stock-lab 會擋、這裡放行：解壓縮不讀目錄；同一段命令裡明寫的變數看得出是哪裡
ONLY_HERE = ["tar xf a.tar -C \"$SOMEWHERE\"", "W=.; cd $W && grep -rn foo src"]

DENIED_IN_TASK = PUSH_ANYWHERE + WRAPPED + API + ENV + DOCKER + STATE
