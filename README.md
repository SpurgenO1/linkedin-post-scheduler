# linkedin-scheduler

Schedule posts (text, or text with an image) to **your own personal LinkedIn profile**, using
LinkedIn's official Posts API. It runs entirely on your computer: a small web page or a
command line, with SQLite for storage. Nothing is hosted anywhere.

It only publishes. It doesn't send connection requests or DMs, and it doesn't scrape anything.

> **Why a queue?** The Posts API has no scheduled-publish field. Posts wait in SQLite with a
> `publish_at` time, and the app calls the API once that time has passed.

> Not affiliated with or endorsed by LinkedIn. You use it with your own LinkedIn developer app
> and your own account, under LinkedIn's API Terms of Use.

**Quick start:** create a LinkedIn app (section 1), install (section 2), put your keys in
`.env`, run `python -m linkedin_scheduler login`, then `python -m linkedin_scheduler web`.

---

## 1. LinkedIn Developer Portal setup

You need your own LinkedIn app. This takes about five minutes.

1. **Create the app.** Go to <https://www.linkedin.com/developers/apps> and click **Create app**.
   - **App name:** anything, e.g. `My Post Scheduler`.
   - **LinkedIn Page:** LinkedIn requires every app to be linked to a Company Page, even though
     this tool posts to your *personal* profile. Choose a Page you admin. If you don't have one,
     use the **Create a new LinkedIn Page** link on the form; a minimal placeholder Page is fine.
   - **App logo:** required. Any square image works.
   - Tick the legal agreement, then click **Create app**.
2. **Verify the Page link (if prompted).** On the **Settings** tab, if the app shows as
   unverified, click **Verify**, generate the URL, and open it while logged in as a Page admin
   (that's you). LinkedIn may hold back product access until this is done.
3. **Add the two products.** On the **Products** tab, click **Request access** on both of these
   and accept their terms. Both are self-serve and are normally approved immediately.
   - **Share on LinkedIn**: grants `w_member_social` (posting as you).
   - **Sign In with LinkedIn using OpenID Connect**: grants `openid` and `profile` (needed for
     `/v2/userinfo`, which returns your member id).
4. **Register the redirect URL.** On the **Auth** tab, under **OAuth 2.0 settings → Authorized
   redirect URLs for your app**, click the pencil icon, then **Add redirect URL**, and enter
   exactly:
   ```
   http://localhost:8000/callback
   ```
   Click **Update**. It must match `LINKEDIN_REDIRECT_URI` in `.env` character for character.
5. **Check scopes.** Still on **Auth**, the **OAuth 2.0 scopes** section should now list
   `openid`, `profile` and `w_member_social`. If `w_member_social` is missing, the
   Share on LinkedIn product hasn't been granted yet.
6. **Copy the credentials.** Under **Application credentials** on the **Auth** tab, copy the
   **Client ID** and **Primary Client Secret** for the next step.

## 2. Install

You need Python 3.10 or newer.

```powershell
git clone https://github.com/SpurgenO1/linkedin-post-scheduler.git
cd linkedin-post-scheduler
python -m venv .venv
.venv\Scripts\Activate.ps1          # macOS/Linux: source .venv/bin/activate
pip install -e .
Copy-Item .env.example .env         # macOS/Linux: cp .env.example .env
notepad .env                        # paste YOUR Client ID and Client Secret
```

Then log in once (a browser tab opens; click **Allow**):

```powershell
python -m linkedin_scheduler login
python -m linkedin_scheduler whoami     # shows your name and when the login expires
```

### Keep your private files private

These files hold your keys, login token, drafts and images. They are listed in `.gitignore`;
never commit them or remove them from it:

| File / folder | What's in it |
|---|---|
| `.env` | your app's Client ID and **Client Secret** |
| `scheduler.db` (+ `-wal`, `-shm`) | your **access token** and all your posts |
| `uploads/` | images added through the web page |
| `posts/` | text drafts / images for `add --file` |

Only `.env.example` (empty placeholders) is meant to be shared. If you ever commit a secret
by accident, regenerate the Client Secret on your app's **Auth** tab.

## 3. Use

### The easy way: the web page

```powershell
.venv\Scripts\Activate.ps1
python -m linkedin_scheduler web
```

Your browser opens <http://127.0.0.1:8765>. On that page you can:
- write the post (with a live 3000-character counter and preview)
- add **up to 9 images** by browsing (select several at once), dragging them in, or pressing
  **Ctrl+V** to paste a screenshot. For a PDF certificate, press **Win+Shift+S**, select it,
  then paste. Reorder them by dragging or with the arrows (the first is the cover), and give
  each one a description.
- choose **Anyone** or **Connections only**
- pick the date and time, or click Now / In 1 hour / Tomorrow 9:00 / Tomorrow 18:00
- edit or cancel scheduled posts, retry failed ones, and delete published posts from LinkedIn
- log in again when your 60-day login runs out

**Keep that terminal window open.** While it runs, it also publishes posts when they're due,
so you don't need a separate `worker`. The page only listens on your own computer
(127.0.0.1). Uploaded images are kept in `uploads/`, which is gitignored.

### The command line

```powershell
linkedin-scheduler login                 # browser opens, you approve, token saved
linkedin-scheduler whoami                # name, author URN, token expiry

linkedin-scheduler add "Shipping v2 today." --at +2h
linkedin-scheduler add "See you at the meetup" --at "2026-11-27 09:30" `
    --image .\banner.png --alt "Meetup banner: Thursday 6pm, Room 4"
linkedin-scheduler add "Just for my network" --at +1d --connections-only
linkedin-scheduler add --file posts\cert.txt --at "2026-11-28 18:00" `
    --image posts\cert.png --alt "Certificate of completion: Python for Everybody" `
    --image posts\stage.jpg --alt "Receiving the certificate on stage"

linkedin-scheduler list                  # everything
linkedin-scheduler list --status failed
linkedin-scheduler cancel 3              # only works while the post is still queued

linkedin-scheduler run                   # publish whatever is due, then exit
linkedin-scheduler worker                # keep polling (default every 30 s; --interval N)
```

`python -m linkedin_scheduler ...` works the same way without the console script.

**`--at`** takes either an offset (`+30m`, `+2h`, `+1d`, `+1d2h30m`) or a wall-clock time
`YYYY-MM-DD HH:MM` in this computer's local timezone. Times in the past are rejected.

**Longer posts: use `--file`.** Write the post in Notepad, save it as UTF-8 (for example
`posts\cert.txt`; the `posts/` folder is gitignored), then run
`add --file posts\cert.txt --at ...`. Line breaks, emoji, hashtags and quotes come through
exactly as written. Typing text with `"double quotes"` straight on the command line is
unreliable: Windows PowerShell 5.1 silently cuts the text at the first embedded quote. `add`
prints back the exact text it stored, so you can check it.

**Exit codes:** `0` OK. `1` bad input, or a post failed during `run`. `2` auth/config
problem (re-run `login`, or check `.env`).

## 4. Keeping it running

Posts go out only while `worker` is running, or each time `run` is invoked. If the computer
is asleep or off at the scheduled time, the post goes out at the next run. It will be late,
but it won't be lost.

**Option A: leave a terminal open with `linkedin-scheduler worker`.**

**Option B: Windows Task Scheduler, `run` every 5 minutes:**

```powershell
schtasks /Create /TN "LinkedIn scheduler" /SC MINUTE /MO 5 /TR "\"C:\path\to\this-repo\.venv\Scripts\linkedin-scheduler.exe\" run"
```

The tool finds `.env` next to the source code (because of the editable `pip install -e .`),
so the task doesn't need a working directory set.

**cron (macOS/Linux):**

```
*/5 * * * * /path/to/project/.venv/bin/linkedin-scheduler run >> /path/to/project/scheduler.log 2>&1
```

`run` and `worker` can run at the same time safely. A post is claimed atomically before it's
sent, so it can't be published twice by two processes.

## 5. How it behaves

### Tokens
- Access tokens last **60 days**. `login` prints the expiry, and `whoami`, `run`, `worker` and
  `add` warn when it's close.
- LinkedIn only issues **refresh tokens** to apps with Marketing Developer Platform access.
  If one was issued, renewal is automatic. If not, which is the normal case, the tool **stops
  and tells you to re-run `login`**. It never attempts a post with an expired token (or one
  within 5 minutes of expiring). Queued posts stay queued and go out on the first `run`
  after you log in again.
- An HTTP 401 while publishing (revoked token) is handled the same way: the post stays queued,
  no attempt is used up, and you're told to log in again.

### Retries and failures
| What LinkedIn returns | What happens |
|---|---|
| `201` + `x-restli-id` header | `published`; post URN saved |
| `429` or `5xx` | Back to the queue with backoff (honours `Retry-After`, else 1 → 2 → 4 → 8 min). After **5 attempts**: `failed` |
| `401` | Post left queued; stop with "re-run login" |
| `426` (API version retired) | Post left queued; stop with "update `LINKEDIN_API_VERSION`" |
| any other `4xx` | `failed` immediately (the request was wrong; retrying won't help) |
| no response (network error) | `failed`, not retried; see the note below |

`last_error` is recorded on every failure and shown by `list`.

**Duplicate risk.** A `5xx` or a dropped connection during post creation is ambiguous:
LinkedIn may have created the post before the error. Retries on `5xx` happen because that's
the policy, so if you see a duplicate in your feed, delete one. Network errors are *not*
retried for the same reason. If a process is killed mid-publish, the post is marked `failed`
after 15 minutes with a "check your feed" note rather than being retried.

### Text
- The **3000-character limit** is checked by `add`, so an over-long post is never queued.
  Characters are counted in UTF-16 units, so an emoji counts as 2. That's the stricter of the
  ways LinkedIn might count, so a post that gets queued shouldn't be rejected for length later.
  The count is taken on your text as written, before escaping.
- `commentary` uses LinkedIn's *little text* format, so `\ | { } @ [ ] ( ) < > # * _ ~` are
  backslash-escaped automatically (`little_text.py`). This means `#hashtags` and `@names` are
  posted as literal text, not as LinkedIn hashtag or mention entities.

### Show posts on your portfolio site (optional)
If your portfolio is a static site in a git repo, the scheduler can add chosen posts to it
automatically.

1. Add `PORTFOLIO_DIR=C:\path\to\your-portfolio-repo` to `.env`. The other `PORTFOLIO_*`
   options are listed in `.env.example`; use your GitHub "noreply" address for
   `PORTFOLIO_COMMIT_EMAIL` if you don't want your real email in commits.
2. Push the portfolio once yourself (`git push`), so your GitHub login is saved.
3. When writing a post, tick **Also add to my portfolio**. Only posts visible to *Anyone*
   can be ticked, and nothing happens until the post is live on LinkedIn.

When a ticked post goes live, the app updates these files in the portfolio repo:

| Path | Contents |
|---|---|
| `data/linkedin-updates.json` | the list of updates, newest first (`date`, `text`, `url`, `image`, `alt`) |
| `data/linkedin-updates.js` | the same data as `window.LINKEDIN_UPDATES = {...}`; load it with a `<script>` tag |
| `assets/updates/` | copies of the posts' images (`<id>.png`, `<id>-2.jpg`, …); each entry lists them in order under `images` (`src`, `alt`), and `image`/`alt` repeat the first one |

It then commits **only those paths** (other work in the repo is left alone) and pushes, which
also pushes any other commits waiting on that branch. Your host (GitHub Pages, Netlify,
Vercel…) redeploys from there. You can add or remove a published post later from its details
panel. Deleting a post from LinkedIn through the app also takes it off the portfolio.

**Preview your website.** The web app gets a **Portfolio** section that shows your actual
site (served from `PORTFOLIO_DIR`) at desktop, tablet or phone width. You can show it as it is
now, with your scheduled posts added, or with the post you're writing added (use the
**Preview on portfolio** button in the editor). Previews are built in memory: nothing is
written to the portfolio folder, saved or published. Cards that aren't live get a dashed
outline. The site runs on a separate origin from the app (`localhost` and `127.0.0.1`), so its
scripts can't reach the scheduler.

You render the data however your site looks. A minimal example:

```html
<section id="updates"></section>
<script src="data/linkedin-updates.js"></script>
<script>
  for (const u of (window.LINKEDIN_UPDATES || {}).updates || []) {
    const card = document.createElement('article');
    card.innerHTML = '<p></p><a target="_blank" rel="noopener">Read on LinkedIn</a>';
    card.querySelector('p').textContent = u.text;
    card.querySelector('a').href = u.url;
    document.getElementById('updates').append(card);
  }
</script>
```

If a push fails (no internet, or GitHub has newer commits), the update stays committed
locally. The app retries every few minutes and shows the problem in the sidebar.

### Images
A post can have up to **9 images** (`.jpg`, `.jpeg`, `.png`, `.gif`, up to 10 MB each). On the
command line, repeat `--image`, with one `--alt` per image in the same order. Files are checked
when you `add` but read at publish time, so don't move them. Images added through the web page
are copied into `uploads/`.

Each image is uploaded with `initializeUpload`, then a `PUT` of the raw bytes. One image is
sent as `content.media`. Two or more are sent as a single multi-image post
(`content.multiImage.images[]`, each with its own `altText`; LinkedIn accepts 2–20). Uploaded
image URNs are cached per image, so if post creation is retried, nothing is uploaded twice.

### API version
Requests send `LinkedIn-Version: 202611` by default. LinkedIn retires old versions, typically
about a year after release, and then answers `426 NONEXISTENT_VERSION`. When that happens,
`run`/`worker` stop and leave your posts queued. Set `LINKEDIN_API_VERSION` in `.env` to a
current `YYYYMM` value from LinkedIn's Posts API docs and run again.

## 6. Project layout

```
linkedin_scheduler/
  config.py       .env loading, endpoints, limits
  auth.py         OAuth login (localhost:8000 catcher + state check), refresh, expiry rules
  api.py          Posts / Images / userinfo client, error classification
  little_text.py  commentary escaping + 3000-char validation
  storage.py      SQLite: posts queue + token
  worker.py       publish-due logic, retry policy, poll loop
  cli.py          argparse commands
  web.py          local Flask app (JSON API + background publisher + login)
  portfolio.py    optional: mirror chosen posts into a static portfolio repo, commit, push
  templates/      index.html
  static/         app.js, app.css (no external libraries; works offline)
  timeutil.py     --at parsing, UTC storage format
tests/            unittest suite (stdlib only, no network)
```

Run the tests:

```powershell
python -m unittest discover -s tests -t . -v
```

## License

MIT. See [LICENSE](LICENSE).
