"""준비된 팀(D812)의 멤버가 지니는 스킬 - 지침이 말하는 순서 옆에 두고 찾아보는 점검표다. toolbase 가 지은 표 - 손으로 고치지 않는다(D857). 고칠 곳은 `toolbase/skills/` 다.

이름은 `agent_practices` 의 절차와 같다. 같은 이름의 스킬이 Studio 에 이미 있으면 그것을 붙이고 여기 글은 쓰지 않는다(`add`).
"""
from __future__ import annotations

SKILLS: dict[str, dict[str, str]] = {skill["name"]: skill for skill in (
    {
        "name": "bug_repro",
        "icon": "bug",
        "title": "Bug reproduction",
        "description": "Makes the bug happen before fixing it",
        "when_to_use": "When something fails and the cause isn't certain yet",
        "tools": "The project's own commands, a debugger, git",
        "task": "Turn a report into the smallest case that always fails.",
        "procedure": """1. Write the report as steps, what should happen and what happens. Ask for the version, the settings and the exact message if they're missing.
2. Repeat the steps on the same version. If it fails only sometimes, run it in a loop and count.
3. Make it smaller. Take away half of the input, the settings or the steps for as long as it still fails.
4. Find when it began: `git bisect`, with the smallest case as the check.
5. Find the first place where a value is wrong. Look at the value before and after each step.
6. Turn the smallest case into a test. Its name says what should be true.
7. If it comes and goes, look at timing, order, shared state, leftovers from an earlier run and differences between computers.""",
        "checks": "The test fails before the fix for the reported reason and passes after it. The cause explains everything in the report.",
    },
    {
        "name": "change_review",
        "icon": "eye",
        "title": "Change review",
        "description": "Reads a change and everything that calls it",
        "when_to_use": "When you check a diff, a branch or a pull request that someone else wrote",
        "tools": "git, code search, the project's tests",
        "task": "Find what breaks in a change before it ships.",
        "procedure": """1. Get the whole change: `git diff <base>...HEAD`, or the files you were given. Read its tests first. They say what the author believes.
2. List the callers of everything that changed and check that each still passes what is expected now.
3. Ask these questions of every changed part:
   - Input: empty, missing, zero, negative, very long, wrong type, another language or time zone.
   - State: called twice, out of order, half finished and started again.
   - Time: two at once, a slow network, a timeout in the middle.
   - Errors: who catches it, what the person sees, what stays open or half written.
   - Data: old records, settings and clients that still use the previous shape.
   - Access: can someone reach this who shouldn't?
   - Size: work inside a loop, a list that only grows.
4. For each suspicion, write the smallest input that shows it and run it.
5. Sort by harm: loses data or lets someone in, stops people, wrong result, slow, hard to maintain.""",
        "checks": "Each finding names a file, a line and the input that fails. Nothing is about style. If nothing was found, the list says what was checked.",
    },
    {
        "name": "design_review",
        "icon": "palette",
        "title": "Design review",
        "description": "Checks reading order, contrast and empty states",
        "when_to_use": "When you look at a screen, a mockup or a change to the interface",
        "tools": "A browser, or pictures of the screen",
        "task": "Find what gets in someone's way on a screen.",
        "procedure": """1. Do the main task without help and note every pause.
2. Look at it 360, 768 and 1440 pixels wide, light and dark, and with text at 200 %.
3. Measure:
   - text against its background at least 4.5:1, large text and icons 3:1
   - targets at least 24 by 24 pixels, 44 on a phone
   - lines of text between 45 and 80 characters
   - spacing from one scale, at most three text sizes in one view
4. Look at every state: empty, loading, one item, very many, very long, failed, offline, not allowed.
5. Use it with the keyboard only. The focus is always visible, follows the reading order and never gets stuck.
6. Read every word. A button says what it does, an error says what to do next, and one thing has one name everywhere.
7. Compare it with two other screens of the product.""",
        "checks": "Each finding shows the place, what someone runs into, the rule or the measurement, and one concrete change.",
    },
    {
        "name": "release_notes",
        "icon": "rocket",
        "title": "Release notes",
        "description": "Says only what changed for the user",
        "when_to_use": "When a version is about to ship, or someone asks what changed",
        "tools": "git, pull requests, issues",
        "task": "Tell the people who use the product what is different for them.",
        "procedure": """1. List the changes since the last release: `git log <last tag>..HEAD`, pull requests and closed issues.
2. Leave out what nobody outside the team will notice.
3. Write each one from the reader's side: what they can do now, what works again, what they must do.
4. Keep this order: must do, new, better, fixed. Leave out a group that is empty.
5. For something that breaks, say who it affects, what to change and what happens if they don't.
6. Use the names people see on the screen. Link each line to its change.
7. Read it as someone who skipped three versions.""",
        "checks": "Each line says what someone can do or must do. Everything that breaks has its steps. Every line has a change behind it.",
    },
    {
        "name": "security_review",
        "icon": "shield",
        "title": "Security review",
        "description": "Follows outside input to where it could do harm",
        "when_to_use": "When a change takes input from outside, handles accounts or secrets, or is about to ship",
        "tools": "Code search, the project's own test copy, public advisories",
        "task": "Find what someone could misuse, and prove it without doing harm.",
        "procedure": """1. Draw the line between outside and inside: who can send what to which place, signed in or not.
2. Follow each value from outside and look for a place where it
   - ends up in a command, a query, a template, a file path or an address without a check
   - ends up on a page without being escaped
   - is used as an id without asking whether it belongs to this person
   - is read by an AI agent that could take it as an order
3. Sign-in: when a session ends, signing out, resetting a password, trying again and again.
4. Secrets: in code, settings, logs, error pages, links, build output and history.
5. What the project trusts: dependencies with known problems, downloads without a checksum, build jobs that run outside code with access.
6. Defaults: open ports, debug mode, wide sharing, rights nobody uses.
7. Rate each one. Critical: anyone can take over or read other people's data. High: it takes an account. Medium: the victim has to make a mistake, or little is gained. Low: hard to use and small.""",
        "checks": "Each finding shows the path from input to harm, a harmless proof and a fix. No secret is written down anywhere.",
    },
    {
        "name": "source_check",
        "icon": "search",
        "title": "Source check",
        "description": "Confirms each claim with its source and date",
        "when_to_use": "When an answer rests on something you looked up",
        "tools": "Web search",
        "task": "Make sure that each claim is really what its source says.",
        "procedure": """1. Rank the sources. First the original: a law, a paper, an official page, code, a filing, a measurement. Then someone who was there. Then an article about it. A post or an AI answer only points the way.
2. Open each one and find the exact sentence or table. Note the link, who published it, its date and the day you read it.
3. Check the words: who says it, about what, for which time and on what basis. A forecast isn't a result. A company writing about itself is one side.
4. Check the numbers: unit, currency, period, sample, percent or percentage points.
5. Find a second source that doesn't quote the first. Follow both back to where they come from.
6. When sources disagree, keep both and say which one is closer to the original.""",
        "checks": "Every claim has a link, a date and the words it rests on. Claims with one source and claims in conflict are marked.",
    },
    {
        "name": "spec_draft",
        "icon": "layers",
        "title": "Requirements",
        "description": "Writes needs that can be checked",
        "when_to_use": "When an idea has to become something a team can build",
        "tools": "The project's own documents",
        "task": "Write down what must be true, so that building and checking can start.",
        "procedure": """1. The problem: who has it, when, how often and what it costs them today.
2. The goal: one sentence, and the one number or behaviour that shows it was reached.
3. What people can do: one line each, starting with who. Put what someone needs first at the top.
4. The check for each line: given this, when that happens, then this is true.
5. The cases people forget: the first time, nothing there yet, too many, two people at once, no connection, no permission, undo.
6. The limits: speed, size, languages, devices, privacy, what must not change.
7. Not now: what was considered and left out, and why.
8. Open decisions: the question, the options, what you recommend and what it depends on.""",
        "checks": "Someone who wasn't there can check every requirement. What is left out is written down. A solution is named only where it was decided.",
    },
    {
        "name": "test_design",
        "icon": "checklist",
        "title": "Test design",
        "description": "Covers the cases most likely to break",
        "when_to_use": "When you decide what to test, or write tests for a change",
        "tools": "The project's test runner",
        "task": "Choose the few tests that would catch the mistakes people notice.",
        "procedure": """1. Write one sentence for each behaviour: given this, when that happens, then this is true.
2. Pick the cases for each one:
   - none, one, two, the most allowed, one more than allowed
   - the first, the last and the one after the last
   - empty text, spaces, emoji, another alphabet, very long text
   - the same thing twice, two at the same time, the other way round
   - the other side says no, answers late or doesn't answer
   - midnight, the end of a month, another time zone, a leap year
3. Keep a case only if it can fail for a reason of its own.
4. Test at the lowest level that still shows what a person would notice. Add one test through the real screen or command for each main path.
5. Make it repeatable: a fixed clock, fixed random numbers, its own data, no order between tests.
6. Break the code on purpose, see the test fail and undo it.""",
        "checks": "Each test fails when its behaviour is broken. The tests pass three times in a row and in another order.",
    },
)}
