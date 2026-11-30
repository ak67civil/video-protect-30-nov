# Video Protection Bot

Publishes the videos and PDFs of a **source** channel into a **target** channel as a caption with a
**👁 View** button. Tapping the button opens the file inside the bot with forwarding and saving disabled.

Features: channel pairs with join links · ordered, fast publishing · automatic topic-wise index ·
global daily limit with abuse warnings · per-user statistics · broadcast · support group with one forum topic
per user · admins (`/add`) · database backup to a Telegram channel.

---

## 1. Create the pieces (all from your phone)

### Telegram
1. **Bot token** — open @BotFather → `/newbot` → copy the token (`BOT_TOKEN`).
2. **API ID / API HASH** — open <https://my.telegram.org> → *API development tools* → create an app (`API_ID`, `API_HASH`).
3. **Your user ID** — send `/start` to @userinfobot (`OWNER_ID`).
4. In BotFather: `/setcommands` → choose your bot → paste the list from section 4.

### MongoDB Atlas (free)
1. Sign up at <https://www.mongodb.com/cloud/atlas> → create a **free M0** cluster.
2. *Database Access* → add a user (username + password, "Read and write to any database").
3. *Network Access* → **Add IP address → Allow access from anywhere (0.0.0.0/0)**. Heroku has no fixed IP.
4. *Connect → Drivers* → copy the `mongodb+srv://…` string, put your password in it (`MONGO_URI`).

The free M0 plan has 512 MB. The bot stores views compactly (counters never expire, the raw view log is
deleted after `VIEW_LOG_RETENTION_DAYS`) and sends a daily backup file to Telegram, so you stay safe.

---

## 2. Deploy on Heroku

1. Put this folder in a GitHub repository (upload the files from the GitHub app/website).
2. Heroku → **New → Create new app** → *Deploy* tab → connect GitHub → select the repository → **Deploy Branch**.
3. *Settings → Reveal Config Vars* → add the variables from section 3.
4. *Resources* tab: the **worker** dyno must be **ON** (pencil icon → toggle → Confirm). There must be **no `web` dyno** —
   this bot is a worker and never opens a port. Use the **Eco** dyno type.
5. *More → View logs*: you should see `Started as @yourbot`.

Updating: push to GitHub and press *Deploy Branch* again.

---

## 3. Heroku Config Vars

| Variable | Required | Value |
|---|---|---|
| `API_ID` | ✅ | number from my.telegram.org |
| `API_HASH` | ✅ | hash from my.telegram.org |
| `BOT_TOKEN` | ✅ | token from @BotFather |
| `OWNER_ID` | ✅ | your numeric Telegram ID |
| `MONGO_URI` | ✅ | `mongodb+srv://user:pass@cluster…` |
| `DB_NAME` | optional | default `protection_bot` |
| `TIMEZONE` | optional | default `Asia/Kolkata` (daily limit resets at local midnight) |
| `BACKUP_CHANNEL_ID` | optional | ID of a **private** channel (bot is admin) for daily backups, e.g. `-1001234567890` |
| `VIEW_LOG_RETENTION_DAYS` | optional | default `365` |
| `ORDER_QUIET_SECONDS` | optional | default `8` — wait this long after the last upload before posting a batch |
| `ORDER_MAX_HOLD_SECONDS` | optional | default `90` — never hold a post longer than this |
| `CATCHUP_INTERVAL_SECONDS` | optional | default `60` — how often missed posts are looked for |
| `WARN_AFTER_TAPS` | optional | default `5` — taps after the limit before the owner is warned |
| `LOG_LEVEL` | optional | default `INFO` |

---

## 4. BotFather command list

```
start - Start the bot
help - Show help
connect - Connect a source and a target channel
pairs - List pairs, links and settings
index - Rebuild the index of a pair
backfill - Import older uploads of a pair
limit - Daily limit per user
stats - Statistics
user - Details of one user
users - Export all users (CSV)
block - Block a user
unblock - Unblock a user
broadcast - Message all users
admins - List admins
add - Add an admin (owner)
remove - Remove an admin (owner)
backup - Database backup (owner)
restore - Restore a backup (owner)
cancel - Cancel the current step
```

---

## 5. First-time setup in Telegram

1. Open your bot → `/start`.
2. Make the bot an **admin** of the source channel and of the target channel (target: *Post messages* + *Delete messages*).
3. Target channel → *Manage channel → Restrict saving content* → **ON** (stops forwarding of the channel posts themselves).
4. `/connect` → forward a message from the source, then one from the target (or send message links / IDs).
5. `/limit` → choose the daily limit (e.g. 1).
6. **Support group (optional):** create a supergroup, enable *Topics*, add the bot as admin with *Manage Topics*,
   then send `/setgroup` inside the group.
7. Upload a video in the source — after a few seconds it appears in the target with 👁 View.

Add helpers with `/add <user id>`; they can use every command except the owner-only ones.

---

## 6. How it behaves

* **Order** — uploads can arrive scrambled. The bot waits until the channel is quiet, then posts the batch
  sorted by the serial number at the start of the caption (`12. Class…`); without numbers it follows upload order.
  Each pair has its own queue, so pairs never slow each other down.
* **Index** — rebuilt at the end of the target channel when a queue is empty. Caption formats understood:
  `Package :`, `Subject Name:` + `Topic Name:`, `🔖 Topic ➾`, `Topic :`, `🏷️ Topic |`, and bracketed titles.
* **Daily limit** — counts *different* items per user per day; re-opening an item is free; resets at local midnight;
  owner and admins are exempt. On the 5th tap after the limit the owner gets a warning (once per user per day)
  with a **Block** button; the user always sees a polite "come back tomorrow" message.
* **Statistics** — `/stats`, `/user <id>`, `/users` (CSV with join time and views).
* **Support** — each new user gets a topic `ID | Name` with a "User joined" note; user messages go there and
  replies written in the topic are delivered to the user.

## 7. Honest limits

* Protected content blocks forwarding, saving and copying, and Android blocks screenshots. It **cannot** stop a
  screenshot on iPhone or a second phone filming the screen. The per-user view log is your deterrent.
* Keep the original posts in the **source** channel; they are the master copy (the bot also stores the Telegram file ID).
* Telegram's own speed limits are the ceiling for posting speed.
* Heroku restarts its dynos about once a day; the bot resumes by itself and picks up anything missed.

## 8. Local run / tests

```
pip install -r requirements.txt
export API_ID=… API_HASH=… BOT_TOKEN=… OWNER_ID=… MONGO_URI=…
python main.py
python -m unittest discover -p "test_*.py"
```
