# AWS Control Bot — CloudFront & EC2 Manager (v5 Ultra)

Bot ya Telegram ya kusimamia **AWS CloudFront**, **EC2**, **Free Tier**, na **Usalama** ndani ya **Docker** (au `systemd + venv`).

## ✨ Vipengele vya v5 Ultra
- **UI Themes & Health Score:** Classic Pro, Minimalist, High-Contrast, timestamps (`Live / Cache`).
- **CloudFront Full Pro:** Data + 10M Requests, 7-day Sparklines, Traffic Forecasting, Latency Tester, 1-Click Clone, Multi-Origin & Smart 5xx Auto-Failover, HTTP/3, Headers, Geo, WAF, ACM SSL, Purge, Backup/Restore.
- **EC2 Full Pro:** Multi-Region Scan, Auto-DNS, Auto-Schedule (EAT), Multi-SG Firewall (Lock-to-CF + TCP/UDP + IP/CIDR), Elastic IP, Snapshots, Launch Templates, SSM.
- **Free Tier & Cost Protection:** EC2 750h & EBS 30GB + Billing Free Tier API + Live USD Watchdog + Zombie Hunter.
- **1-Click Security Audit:** Ports hatari `0.0.0.0/0` + CloudFront Force HTTPS.
- **Quick Search (`/find`), Bulk Actions & Inventory CSV.**

---

## 🆕 1. Kuweka Kwenye VPS Mpya (Repo ni **Private**)

### A. Tengeneza SSH Deploy Key kwenye VPS mpya
```bash
apt-get update -y
apt-get install -y git curl openssh-client
mkdir -p ~/.ssh && chmod 700 ~/.ssh

ssh-keygen -t ed25519 \
  -C "cfbot-vps-mpya" \
  -f ~/.ssh/cfbot_deploy \
  -N ""

cat ~/.ssh/cfbot_deploy.pub
```
Nakili mstari wote (`ssh-ed25519 ...`) kisha weka kwenye GitHub:
1. Fungua: **https://github.com/Kabut27/Cfbot/settings/keys**
2. Bonyeza **Add deploy key**
3. Title: `cfbot-vps-mpya`
4. Paste key kwenye kisanduku cha **Key**
5. Tiki **Allow write access** *(muhimu kwa auto-sync)*
6. Bonyeza **Add key**

### B. Clone na Deploy
```bash
ssh-keyscan github.com >> ~/.ssh/known_hosts

GIT_SSH_COMMAND="ssh -i ~/.ssh/cfbot_deploy -o IdentitiesOnly=yes" \
  git clone git@github.com:Kabut27/Cfbot.git /root/cfbot

cd /root/cfbot
git config core.sshCommand \
  "ssh -i /root/.ssh/cfbot_deploy -o IdentitiesOnly=yes"

sudo bash deploy.sh
# Au kwa RAM ndogo (bila Docker):
# sudo bash deploy.sh --no-docker
```
*(Kama `.env` haipo, `deploy.sh` itafungua `install.sh`, kuuliza `BOT_TOKEN`, na kutengeneza encryption key.)*

### C. Njia Mbadala: Private Repo kwa HTTPS + Token (bila SSH)
1. GitHub → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. Chagua repo **`Cfbot`** pekee → Permissions: **Contents = Read and write**.
3. Kwenye VPS:
```bash
git clone https://github.com/Kabut27/Cfbot.git /root/cfbot
# Username: Kabut27
# Password: <weka token yako>
cd /root/cfbot && sudo bash deploy.sh
```

### D. Washa Two-Way GitHub Auto-Sync (kila dakika 2)
Baada ya hatua B (ukishatiki **Allow write access** kwenye Deploy Key):
```bash
cd /root/cfbot
sudo bash setup_git_sync.sh
```

---

## ♻️ 2. Kuhamia VPS Mpya Bila Kupoteza Accounts (Migration)

> **Muhimu:** `.env` ina encryption key (Fernet) ya kusoma AWS credentials kwenye `data/`. **Lazima** uhamishe `.env` na `data/` pamoja!

```bash
# 1. VPS ya zamani (simamisha kwanza):
cd /root/cfbot && docker compose down
scp -r .env data root@IP_YA_VPS_MPYA:/root/cfbot/

# 2. VPS mpya (baada ya git clone /root/cfbot):
cd /root/cfbot && sudo bash deploy.sh
```
*(Usiache VPS mbili zikiwa na `BOT_TOKEN` moja ili kuepuka `409 Conflict`.)*

---

## 🔄 3. Ku-update & Amri za Kila Siku
```bash
cd /root/cfbot
sudo bash deploy.sh               # Pull + AST + build + healthcheck + rollback
sudo bash deploy.sh --no-pull     # Deploy local bila pull
docker compose ps                 # Hali ya bot
docker compose logs -f --tail=50  # Logs
docker compose restart            # Restart
```

### Logs za Auto-Sync
```bash
journalctl -u cfbot-git-sync.service -n 30 --no-pager
systemctl status cfbot-git-sync.timer
```

---

## 🗑️ 4. Ku-uninstall CFBot Pekee
```bash
systemctl disable --now cfbot-git-sync.timer 2>/dev/null || true
cd /root/cfbot && docker compose down --rmi local --volumes --remove-orphans
rm -rf /root/cfbot
```
