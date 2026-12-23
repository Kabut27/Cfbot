# AWS Control Bot — CloudFront & EC2 Manager (v5 Ultra Modular)

Bot ya Telegram ya kusimamia **AWS CloudFront**, **EC2**, **Free Tier**, na **Usalama** kwenye accounts nyingi, ndani ya **Docker** (au `systemd + venv`).

## ✨ Vipengele vya v5 Ultra
- **UI Themes & Health Score:** Classic Pro, Minimalist, High-Contrast, Health Score Badges, timestamps (`Live / Cache`).
- **CloudFront Full Pro:** Data + 10M Requests, 7-day Sparklines, Traffic Forecasting, Origin & Edge Latency Tester, 1-Click Clone, Multi-Origin Failover & Smart 5xx Auto-Failover, HTTP/3, Read Timeout, Custom Headers, Geo Restriction, WAF WebACL, ACM SSL, Purge, Backup/Restore.
- **EC2 Full Pro:** Multi-Region Scan, Start Auto-DNS Prompt, Auto-Schedule (Sleep/Wake EAT), Multi-SG Paginated Firewall (1-Click Lock-to-CF + TCP/UDP + Custom IP/CIDR), Elastic IP, Snapshots, Launch Templates, SSM.
- **Free Tier + Cost Protection:** EC2 750h & EBS 30GB + Billing Free Tier API + Live USD Bill Watchdog + Zombie Resource Hunter.
- **1-Click Security Audit:** Ports hatari `0.0.0.0/0` na CloudFront zisizolazimisha HTTPS (`Lock → CF`, `Close`, `Force HTTPS`).
- **Quick Search (`/find`), Bulk Actions & Inventory CSV.**

---

## 🆕 1. Kuweka Kwenye VPS Mpya (Kutoka GitHub — Fresh Install)

### A. Kama repo ni **Private**, tengeneza deploy key ya SSH
```bash
apt-get update -y && apt-get install -y git curl
ssh-keygen -t ed25519 -C "cfbot-vps-mpya" -f ~/.ssh/cfbot_deploy -N ""
cat ~/.ssh/cfbot_deploy.pub
```
Weka public key kwenye: **GitHub → `Kabut27/Cfbot` → Settings → Deploy keys → Add deploy key** *(tiki Allow write access kama unataka auto-sync)*.

### B. Clone na deploy kwa amri moja
```bash
GIT_SSH_COMMAND="ssh -i ~/.ssh/cfbot_deploy -o IdentitiesOnly=yes" \
  git clone git@github.com:Kabut27/Cfbot.git /root/cfbot
cd /root/cfbot
git config core.sshCommand "ssh -i /root/.ssh/cfbot_deploy -o IdentitiesOnly=yes"
sudo bash deploy.sh              # Docker mode (default)
# au kwa RAM ndogo:
sudo bash deploy.sh --no-docker  # systemd + venv mode
```
*(Kama `.env` haipo, `deploy.sh` itafungua `install.sh` na kuuliza `BOT_TOKEN`, kisha kutengeneza encryption key na kuwasha bot.)*

---

## ♻️ 2. Kuhamia VPS Mpya Bila Kupoteza Accounts (Migration)

> **Muhimu:** `.env` ina encryption key (Fernet) ya kusoma AWS credentials ndani ya `data/`. **Lazima** uhamishe `.env` na `data/` pamoja!

```bash
# 1. Kwenye VPS ya zamani (simamisha kwanza ili data iwe safi):
cd /root/cfbot && docker compose down
scp -r /root/cfbot/.env /root/cfbot/data root@IP_YA_VPS_MPYA:/root/cfbot/

# 2. Kwenye VPS mpya (baada ya git clone /root/cfbot):
cd /root/cfbot && sudo bash deploy.sh
```
*(Usiache VPS zote mbili zikiwa zimewashwa na `BOT_TOKEN` moja ili kuepuka `409 Conflict`.)*

---

## 🔄 3. Ku-update & Amri za Kila Siku
```bash
cd /root/cfbot
sudo bash deploy.sh              # Vuta GitHub + AST check + build + healthcheck + auto-rollback
sudo bash deploy.sh --no-pull    # Deploy code iliyopo VPS bila kuvuta GitHub
docker compose ps                # Hali ya container
docker compose logs -f --tail=50 # Logs za moja kwa moja
docker compose restart           # Restart bot
```

### Logs za Two-Way GitHub Auto-Sync (kama umeweka timer)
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
