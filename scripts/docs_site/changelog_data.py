"""What changed in Ask, newest first: the Changelog page (includes.changelog) and the line about the
newest change on the first page (includes.latest).

One entry per release: the commit to update to and its date as git has it (tests/docs_site.py checks
both against the repository), a title, one or two sentences, and the changes. A release may say what
to do when updating ("update"). Text takes `code` and [a link](page.html#heading).

Plain words, no site and no person named, and security changes at the level of what they protect,
never how a hole could be used.
"""

KINDS = [
    ("new", "New"),
    ("improved", "Improved"),
    ("changed", "Changed"),
    ("fixed", "Fixed"),
    ("security", "Security"),
]

RELEASES = [
    {
        "date": "2026-12-29", "version": "47694fa",
        "title": "The code tool in the add-on",
        "announce": "The add-on can now have the code tool: Python and R in a sealed box",
        "summary": "A site that adds Ask to its own Chiron can now switch on the code tool too. It is off unless you "
                   "add it, and an add-on without it is as it was.",
        "changes": [
            ("new", "One more file, `compose.code.yml`, adds the runner beside Ask. The runner has no network and is given "
                    "none of the site's logins. See [Switch it on](code-tool.html#on-addon)."),
            ("new", "`python3 check.py --code` tries both boxes. With the tool on, the whole check also asks a question "
                    "that needs code and compares it with Chiron's count."),
            ("improved", "The docs say to check the PHI marks in Chiron's data dictionary before switching the tool on: "
                         "code is never given a marked field, and an unmarked birth date or city is an ordinary field."),
        ],
        "update": "Update as usual ([Update Ask](updating.html#update)). Nothing changes unless you add the code tool.",
    },
    {
        "date": "2026-12-20", "version": "4c54e43",
        "title": "Ask, redesigned",
        "announce": "Ask has a new look: cleaner answers, question box and list of chats",
        "summary": "The Ask page is redrawn: the new chat page, answers, the question box, the list of chats, Questions, "
                   "Share, People and New group chat. The Trace is as it was. Save question is gone, and PDF reports "
                   "made in a chat work again.",
        "changes": [
            ("changed", "A new chat opens with the dataset's name and a line on what Ask does, then Try: topic chips and "
                        "questions to start from, built from the dataset. Under them, one line to start a group chat and "
                        "one to learn more about Ask."),
            ("changed", "Under an answer: Query, then Trace and Report a problem in plain words, and two questions under "
                        "Ask next. Numbers in tables line up on the right."),
            ("changed", "The question box is rounder, with a round Send button. Stop is a dark round button with a "
                        "turning ring. The model is a small button with its own menu, and the Opus offer shows inside "
                        "the box. A chat you can only read says so in a bar, with Clone."),
            ("changed", "While Ask works, one line says what it is doing and for how long, and a second what it has "
                        "done."),
            ("changed", "The list of chats: one line per chat, with the star and Delete when you point at it. Chats are "
                        "listed by day and month, and a starred chat keeps its place, marked with a star. Under Shared, "
                        "a group shows its newest question and a shared chat who shared it. See "
                        "[Your chats](using-ask.html#chats)."),
            ("changed", "Save question is gone. Questions lists the dataset's team questions, found by their words or a "
                        "topic; admins add them on the Admin page. Questions saved with it before are kept, but no "
                        "longer listed. See [Team questions](using-ask.html#questions)."),
            ("changed", "Share, People and New group chat are redrawn. On a wide screen, People opens beside the chat."),
            ("fixed", "PDF reports made in a chat had failed since 17 Dec: two parts of the page had the same name. "
                      "They are made again, and a check makes sure no part of a page shares its name with another."),
            ("fixed", "The card at the top of a shared or group chat gave its number of questions as \"3 undefined\". "
                      "It says \"3 questions\" again."),
            ("fixed", "Clicking a person at the top of a group chat opened People and closed it at once."),
            ("fixed", "New chat, pressed just after opening another chat, no longer shows the new chat page scrolled "
                      "down."),
        ],
        "update": "Update as usual ([Update Ask](updating.html#update)).",
    },
    {
        "date": "2026-12-20", "version": "4e2a70a",
        "title": "Every figure is checked before an answer is shown",
        "announce": "Every figure in an answer is checked before it is shown",
        "summary": "Ask now checks every figure an answer gives against what Chiron or a code run returned, not only "
                   "the one it opens with. An answer that fails is asked for once more, and a figure Ask still cannot "
                   "check is named under the answer.",
        "changes": [
            ("improved", "Every figure in an answer, in its words, tables, charts and PDF reports, is checked before the "
                         "answer is shown. It must be one Chiron or a code run returned (or rounded from one with more "
                         "digits), one the question or an earlier answer gave, or a percentage, sum or difference that "
                         "code works out again from two figures beside it. Before, only the figure an answer opened with "
                         "was checked. See [Where a figure comes from](accuracy.html#source)."),
            ("improved", "An answer with a figure from no tool is held back and the AI is asked once to check it. The "
                         "answer that comes back is shown with a line naming any figure Ask still could not check."),
            ("fixed", "A figure is no longer rounded from one that was already rounded: code printed p = 0.0875 and an "
                      "answer said p = 0.088, where 0.087 was right. The code tool now prints each figure as the answer "
                      "gives it, and the answer copies it as printed."),
            ("improved", "The Trace shows the check figure by figure: the result each figure came from, what it was "
                         "rounded from, and the two figures a percentage was worked out from."),
            ("improved", "The server's nightly checks and the Security tab include the new check, under Answers are right."),
            ("fixed", "The check reads quoted text in an answer as quickly however long the answer is: a long run of "
                      "opening quotes no longer slows it. The server's checks found it on their first run after the "
                      "release."),
        ],
        "update": "Update as usual ([Update Ask](updating.html#update)).",
    },
    {
        "date": "2026-12-20", "version": "723bb18",
        "title": "A Security tab for admins",
        "announce": "A Security tab: Ask's protections, checked every night",
        "summary": "Admins see Ask's 14 protections on a new Security tab, each with the checks behind it and when they "
                   "last ran. The checks run outside Ask, every night. Chiron's page no longer stays blank when the "
                   "sign-in in front of it has expired.",
        "changes": [
            ("new", "A Security tab on the Admin page, for admins only: the 14 protections, the checks behind each, "
                    "where and when they ran, the runs, and a banner when a check fails or the checks stop running. It "
                    "shows counts and the names of checks, never an answer or a value from the data."),
            ("new", "The checks run from a timer on the server, outside Ask: the quick ones every night, the full ones "
                    "with real questions once a week. Run quick checks and Run full checks start a run now, Stop ends "
                    "one. Set up once with `deploy/security/checks.py install`."),
            ("new", "Code runs on the Usage tab: who ran code, how many runs, how many failed, the time in the box and "
                    "the languages."),
            ("fixed", "Chiron's page is no longer left blank when its own files cannot load, as happens when the "
                      "sign-in in front of it has expired: it goes through the sign-in once and comes back, and if that "
                      "does not help it says so, with a Sign in again button."),
            ("improved", "A group a statistical method made (a cluster) is described by what the code counted in it, so "
                         "a group is no longer called \"patients with no X\" when a few of them have X."),
            ("improved", "The add-on pins the packages a site's own Chiron brought in when it was tested (django-q2, "
                         "openpyxl and two they need), so a rebuild takes the same versions."),
            ("security", "opentelemetry-api 1.45.2, with its makers' fixes for two findings rated medium."),
            ("security", "On the full stack, the web server keeps the referrer policy Ask's pages ask for, so a link "
                         "followed from an Ask page no longer tells the other site the server's name. The new checks "
                         "found it on their first run."),
            ("improved", "The Security page opens with the checks at a glance: Ask and the add-on, the checks behind each "
                         "promise, where they ran, and the scans of the images."),
            ("improved", "The docs open in light mode. Dark is one click on the button at the top, and stays picked."),
        ],
        "update": "Update as usual ([Update Ask](updating.html#update)). On the full stack, set up the Security tab's "
                  "checks once, `sudo python3 deploy/security/checks.py install`, then recreate the Ask container.",
    },
    {
        "date": "2026-12-19", "version": "17c5411",
        "title": "Security updates, and a group chat from a conversation",
        "announce": "Security updates for Ask's packages and images",
        "summary": "Django and Django REST framework security releases, images built from base images pinned by their "
                   "fingerprint, and a shared conversation can become a group chat. These docs now open from Ask itself.",
        "changes": [
            ("security", "Django 5.2.20 and Django REST framework 3.18.3, with their makers' security fixes (Django rates "
                         "two of them high), and newer certifi, PyJWT and urllib3."),
            ("security", "Every image starts from a base image pinned by its fingerprint and takes Debian's security "
                         "updates when it is built. The image that serves people and the code boxes keep no package "
                         "installer."),
            ("new", "Turn into a group chat: the owner of a shared conversation can make it a group chat from Share. The "
                    "group can be no lower than the answers so far, and each person it was shared with is checked at "
                    "the group's level first."),
            ("new", "These docs open from the new chat area (\"Learn more about Ask\"), served by Ask at `/ask/docs/`."),
            ("fixed", "A chat removed by the limit on kept chats no longer comes back."),
        ],
        "update": "Update as usual ([Update Ask](updating.html#update)). Where the code tool is on, build its two box "
                  "images again as well ([The code tool](code-tool.html#on)).",
    },
    {
        "date": "2026-12-18", "version": "f961409",
        "title": "The code tool, sealed tighter",
        "announce": "The code tool, and a security review in seven rounds",
        "summary": "The last three rounds of the December security review, all on the code tool: its runner became a "
                   "locked service of its own, and runs take fair turns.",
        "changes": [
            ("security", "The code runner is a service of its own: no network, a read-only disk, and the only container "
                         "given Docker's socket. It starts only when the code tool is on."),
            ("security", "Each code box gets control-group and message spaces of its own, also on a server with the older "
                         "control groups (cgroup v1)."),
            ("improved", "Runs take fair turns: one box at a time, at most 4 runs waiting or going for one person and 6 "
                         "for one answer. The page says \"Waiting for the code box\" while a run waits."),
            ("improved", "An answer that ends (the page closed, a newer question, the time limit) ends its code, and its "
                         "box is removed within seconds."),
            ("improved", "What code may keep has a ceiling: 12 files and 32 MB from a run, 64 MB from an answer, 512 MB "
                         "across one person's conversations."),
            ("improved", "A value recorded in several spellings reaches code in one, the one Ask's own counts use, so a "
                         "figure worked out in code agrees with a count."),
            ("improved", "Code gets a big table whole: up to 1,000,000 rows a table."),
            ("improved", "A saved report's columns change in plain words: add, remove, move or set one."),
            ("fixed", "An answer shows the last code run that worked, not a later one that failed."),
            ("fixed", "A variable with tens of thousands of values no longer holds an answer up for minutes."),
        ],
        "update": "The code tool stays off until a site switches it on, and is only in the full stack for now. "
                  "[The code tool](code-tool.html#on) has the steps.",
    },
    {
        "date": "2026-12-17", "version": "7b11605",
        "title": "Security review, rounds one to four",
        "summary": "Ask was tried the way an attacker would. Two of the problems found were serious: one let any "
                   "signed-in person take over the Ask server, the other let them read its files. Both are closed "
                   "here, with everything else these rounds found.",
        "changes": [
            ("security", "A question reaches the model program only as text: never as an option, a command or a file "
                         "to attach. The program reads no file and runs no hook of its own."),
            ("security", "Only the Ask page's own request can ask a question, not a page load or a link."),
            ("security", "Ask changes something in Chiron (the Results tab, a saved report) only when the person's own "
                         "message asks for it. Deleting a report takes a button."),
            ("security", "An answer is words, tables and the page's own charts: no pictures, forms, styles or links "
                         "to click."),
            ("security", "Every Ask page sends the browser a strict policy (`CHIRON_MCP_PAGE_POLICY`), and each library "
                         "it loads is pinned to its published fingerprint."),
            ("security", "Behind a sign-on gateway, the person the gateway names is the person on every request, and "
                         "the password form signs nobody in."),
            ("security", "The app containers hold none of root's powers and cannot gain any."),
            ("security", "A question travels in the body of its request, never in its address, so web server logs do "
                         "not hold it."),
            ("security", "A table downloaded as CSV or TSV marks any cell a spreadsheet would run as a formula."),
            ("new", "Limits: a question's length, answers being written at once for one person and across everyone, "
                    "and a request's size. When the server is full, a question waits up to a minute for a place."),
            ("improved", "Charts made by code are drawn by the Ask page itself, from their figures."),
            ("improved", "Lighter charts, and a thin scroll bar in the chat list that shows only under the pointer."),
            ("improved", "\"Save my results as a report\" keeps the Results tab's columns, their settings and the "
                         "sort, as they are."),
        ],
        "update": "A copy of Ask from before this date should be updated now. "
                  "[Day to day](running.html#tasks) has the steps, and [Security](security.html) the whole review.",
    },
    {
        "date": "2026-12-17", "version": "629429e",
        "title": "Chat names, chats that stay, one Shared section",
        "summary": "Chats get short names and a star, and shared and group chats sit together at the top of the list.",
        "changes": [
            ("new", "A new chat is named on its first answer, in 2 to 5 words."),
            ("new", "A star saves a chat. A site can keep a number of chats per person on a dataset "
                    "(`CHIRON_MCP_KEEP_CHATS`; the full stack keeps 50): past it the oldest goes, but never a saved, "
                    "shared or group chat."),
            ("new", "Before a question for a PDF or for code goes to another model, Ask offers to switch to Opus 5.5."),
            ("new", "The code tool, off until a site switches it on: Python and R on a person's own data, in a sealed "
                    "box."),
            ("new", "One Shared section at the top of the chat list, for group chats and chats shared with you."),
            ("new", "A card at the top of a shared or group chat says whose it is and what you can do in it."),
            ("improved", "Clearer People, Share and New group chat panels, with the reason a colleague cannot continue "
                         "a chat."),
            ("improved", "Two suggested follow-ups instead of three."),
            ("changed", "Only a group's owner removes an admin or changes an admin's role. A group chat cannot be "
                        "copied."),
            ("fixed", "The page no longer deletes chats on the server when a browser holds many."),
        ],
    },
    {
        "date": "2026-12-15", "version": "27f1e91",
        "title": "Age groups, any record of a kind, the add-on on a site's own Chiron",
        "summary": "New ways to ask, group chats that show who is talking, and an add-on that sets up on a site's own "
                   "Chiron by its guide alone.",
        "changes": [
            ("new", "Age groups: today, on a given day or at death, in ten-year groups or groups of your own."),
            ("new", "Any record of a kind, such as \"patients with at least 3 conditions\"."),
            ("new", "Group chats say who asked each question and who Ask is answering, and the chat list shows each "
                    "group's newest question."),
            ("changed", "Someone a chat is shared with can share it on, for reading. Only the owner lets someone "
                        "continue it."),
            ("improved", "The add-on starts Ask's tools with any settings module, not only `project/settings.py`."),
            ("improved", "The add-on's `check.py` says whether Ask's Chiron tools started, and whether Ask can read "
                         "people's logins."),
            ("improved", "The Ask tab fits itself between a site's header and footer, whatever their height."),
            ("improved", "Full stack: a copied dataset carries Chiron's own record of its load, so Ask can say when it "
                         "was loaded."),
        ],
        "update": "On the add-on, copy `ui/ask.tsx` to the UI again and rebuild it.",
    },
    {
        "date": "2026-12-14", "version": "94cd627",
        "title": "Continue at the owner's access, and fixes from real answers",
        "summary": "A colleague with more access than the owner can now continue a conversation, and seven fixes came "
                   "from checking a live site's answers against SQL.",
        "changes": [
            ("changed", "A colleague may continue a conversation when their access covers the owner's, with the same "
                        "permission groups. Their questions there run at the owner's access, so everyone in it can "
                        "read every answer."),
            ("fixed", "\"The conditions of women with obesity\" counts all of their conditions, not obesity alone, and "
                      "a date's average is a date. Five more fixes of the same kind."),
            ("fixed", "Full stack, behind a sign-on gateway: signing out and the login page work, and working in Ask "
                      "counts as activity for the UI's idle sign-out."),
            ("fixed", "Full stack: an expired sign-in no longer leaves the Chiron page blank."),
        ],
    },
    {
        "date": "2026-12-08", "version": "3ec5b8e",
        "title": "Group chats",
        "summary": "Several named people in one conversation, and models from a second model server in the menu. Both "
                   "stay off until a site switches them on.",
        "changes": [
            ("new", "Group chats: several named people in one conversation on one dataset. Every answer is given at "
                    "the group's own level, fixed when it is made, whoever asks (`CHIRON_MCP_GROUP_CHATS=1`)."),
            ("new", "A second model server, such as an institution's own, can add models to the menu "
                    "(`CHIRON_MCP_ASK_SERVER_URL`)."),
        ],
    },
    {
        "date": "2026-12-01", "version": "3cbc6f0",
        "title": "PHI flags and permission groups, and how Ask works",
        "summary": "Every kind of account was checked against Chiron's own API on datasets with PHI-flagged variables "
                   "and permission groups, and what that found is fixed.",
        "changes": [
            ("security", "The access ceiling reaches Chiron's own engine, so PHI-flagged variables follow it too."),
            ("security", "Nothing kept between questions crosses people: lists and summaries are kept per set of "
                         "rights."),
            ("security", "Sharing, continuing and copying a conversation compare permission groups, as well as the "
                         "level and the names right."),
            ("new", "A page on how Ask works, for the people who use it, one click from a new chat."),
        ],
    },
    {
        "date": "2026-11-25", "version": "9715eeb",
        "title": "PDF reports, charts in full color, a question library",
        "summary": "Answers can become PDF reports, every chart can be saved as a picture, a table or a spreadsheet, "
                   "and questions can be saved and shared with a team.",
        "changes": [
            ("new", "PDF reports made in the chat, holding exactly what was asked for, built in the person's browser."),
            ("new", "Charts as cards with Image, CSV and Table buttons, in full color checked for color blindness, "
                    "with an Excel download."),
            ("new", "A question library: questions saved to ask again, and team questions an admin checks again "
                    "later. The Questions button sits in the top bar."),
            ("improved", "A cleaner page: one set of controls, no account box in the top bar, and a trace that opens "
                         "on its numbers."),
            ("fixed", "A PDF's tables always fit the page."),
        ],
    },
    {
        "date": "2026-11-23", "version": "d3db02f",
        "title": "The add-on guide, for any Chiron",
        "summary": "A plain guide to adding Ask to a Chiron that already runs, and to taking it away again.",
        "changes": [
            ("new", "A step-by-step guide, `askpatch/guide.md`, with a prompt that lets an AI assistant do the setup."),
            ("new", "OpenAI, Gemini and models on your own network, through a translator (LiteLLM)."),
            ("new", "The Ask tab for any Chiron UI, a Chiron in Docker, any Postgres, Windows, and proxies."),
            ("new", "On a computer of one's own, Ask opens directly, with no web server in front."),
        ],
    },
    {
        "date": "2026-11-17", "version": "1550517",
        "title": "Continue together, and figures per patient",
        "summary": "Colleagues can ask in one conversation, access is checked every time a conversation opens, and "
                   "Ask answers questions about each patient's own figures.",
        "changes": [
            ("new", "The owner can let named colleagues continue a conversation with them, and a colleague can keep "
                    "a copy of one shared with them."),
            ("new", "A rule for who may read a shared answer (`CHIRON_MCP_SHARE_RULE`), checked every time anyone "
                    "opens a conversation, their own included."),
            ("new", "Figures per patient, the time between two events, counts over time, and either-or groups."),
            ("new", "Admin page: Make admin buttons, a line on each access level, and reported answers in a tab of "
                    "their own, with who reported each."),
            ("fixed", "A refused name gives the real reason: the names switch, not the access level."),
            ("fixed", "The digits in a patient id or a date are no longer taken for an answer's figure."),
        ],
    },
    {
        "date": "2026-11-13", "version": "26f54c3",
        "title": "Records with dates, charts over time, sharing",
        "summary": "A patient's records come with their dates, readings can be drawn over time, and conversations "
                   "can be shared.",
        "changes": [
            ("new", "A patient's records with their dates, and charts of readings over time."),
            ("new", "Share a conversation, Export PDF, and Report a problem under an answer."),
            ("new", "A model server of your own (`ANTHROPIC_BASE_URL`; `ASK_BASE_URL` in the full stack)."),
            ("improved", "A Query button when an answer names its cohort in its opening, and a question about "
                         "\"them\" with no earlier group asks which patients are meant."),
        ],
    },
    {
        "date": "2026-11-06", "version": "1f264a9",
        "title": "Conversations that stay, usage, and sign-on by header",
        "summary": "Conversations are kept by the server, admins see usage and access in one place, and a sign-on "
                   "gateway can sign people in.",
        "changes": [
            ("new", "Conversations are kept by the server and follow a person to any browser."),
            ("new", "A usage page: cost per person, model, dataset and day, and who has what access, changed there "
                    "with a log."),
            ("new", "Sign-on by a gateway's request header."),
            ("new", "`/whoami`: who Ask answers as, and their access on each dataset."),
            ("security", "Names are withheld on every path from an account that may not see them, checked by a suite "
                         "that attacks instead of asking."),
        ],
    },
    {
        "date": "2026-11-03", "version": "f6b8d3a",
        "title": "Ask as an add-on",
        "summary": "Ask can be added to a Chiron that already runs, without changing Chiron.",
        "changes": [
            ("new", "The add-on: one container built from the site's own Chiron code, one route in its web server, "
                    "one setting in its UI. It comes out the same way."),
            ("new", "A call log: one line for every model call and every Chiron call."),
            ("fixed", "An account with aggregate access only can ask for breakdowns."),
        ],
    },
    {
        "date": "2026-10-27", "version": "977bce1",
        "title": "Right answers from any model, and a trace under each",
        "summary": "The model describes a question and Chiron's own code counts it, so an answer no longer depends on "
                   "the model getting Chiron's mechanics right. Each answer shows how it was made.",
        "changes": [
            ("new", "A trace under every answer: each model step and each Chiron call, with its input, output, time "
                    "and cost."),
            ("improved", "Questions are described in plain terms, and Chiron's own code builds and counts them."),
            ("improved", "An answer whose main figure came from no tool is held back and checked once."),
            ("new", "A model menu, with Haiku by default, and the time between two records (\"within 90 days "
                    "after\")."),
            ("security", "Columns that identify a person are refused to an account that may not see them, and "
                         "identifying values are never kept in the value cache."),
        ],
    },
    {
        "date": "2026-10-13", "version": "9c13247",
        "title": "The Results tab, your own AI client, a path prefix",
        "summary": "Ask edits the Results tab, people can connect their own AI clients, and the full stack can live "
                   "under a path.",
        "changes": [
            ("new", "Ask edits the Results tab, and changes how a report's columns are aggregated."),
            ("new", "An MCP endpoint for people's own AI clients, with a sign-in that makes each caller their own "
                    "Chiron user."),
            ("new", "The full stack under a path prefix (`BASE_PATH`)."),
            ("security", "The full stack has no one-click admin: the admin account has a password of its own."),
            ("fixed", "A slow or abandoned answer no longer locks its conversation."),
        ],
    },
    {
        "date": "2026-09-28", "version": "560fa22",
        "title": "Ask begins",
        "summary": "A chat inside the Chiron UI that answers questions about a dataset with Chiron's own tools.",
        "changes": [
            ("new", "The Ask tab in Chiron: a question in plain words, an answer with Chiron's counts, and a button "
                    "that opens the patients in Chiron."),
            ("new", "Follow-up questions, breakdowns by group, and report editing."),
            ("new", "Conversation history, starter questions from the dataset's own values, and suggested "
                    "follow-ups."),
            ("new", "The full stack: Chiron, its UI, Ask and Postgres behind one address, with made-up patients."),
        ],
    },
    {
        "date": "2026-09-15", "version": "5f3fcc8",
        "title": "Chiron MCP",
        "summary": "Where Ask started: Chiron's data offered to an AI client as read-only tools.",
        "changes": [
            ("new", "An MCP server for Chiron: read-only tools for datasets, cohorts, counts, exports and saved "
                    "reports."),
            ("new", "A one-command demo with 300 made-up patients."),
        ],
    },
]
