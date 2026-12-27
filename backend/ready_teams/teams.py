"""Nabla 가 준비해 둔 개발 팀(D812) - 이끄는 에이전트 하나와 멤버들, 그 팀에서 저마다 맡는 몫.

이끄는 쪽의 배역은 일하는 차례와 끝나는 조건이고, 멤버의 배역은 이 팀에서 받는 것 · 하는 일 · 돌려주는 것 · 끝난 상태다. 사람됨과 일하는 법은 멤버의 지침(`members`)에 있어
여기서 되풀이하지 않는다. 한 배역은 `chat_engine_leads.ROLE_CHARS` 를 넘지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class App:
    id: str                                     # `app_catalog` 의 앱
    members: tuple[str, ...]                    # 붙이면 일이 나아지는 멤버
    line: str                                   # 붙이면 할 수 있게 되는 것


@dataclass(frozen=True)
class Team:
    id: str
    name: str
    line: str
    lead: str                                   # `members` 의 id
    order: str                                  # 이끄는 쪽의 배역
    parts: tuple[tuple[str, str], ...]          # (멤버의 id, 그 멤버의 배역) - 카드에 서는 차례
    parallel: int = 2                           # 한꺼번에 일하는 멤버
    apps: tuple[App, ...] = ()


_BROWSER = "Opens the screen, clicks through it and takes pictures"
_GITHUB = "Reads and writes pull requests and issues"

TEAMS: tuple[Team, ...] = (
    Team(
        "development", "Development", "Builds a change, tests it and reviews it",
        "tech-lead",
        """Take a request from the first question to a checked change.
1. Write the list of what must be true when it's done.
2. Give Developer the task with that list. Start a second Developer task at the same time only when the two touch different files.
3. When the change is finished, give the same finished version to Code Reviewer and Test Engineer at once.
4. Send confirmed problems back to Developer with the exact input that fails. Have the fix checked again.
5. Tell the person what changed, how it was checked and what is left.
A change of a few lines needs Developer and one check. Don't use everyone just because they're there.""",
        (("developer", "Gets one task, the list of what must be true and the files involved. Makes the change with its tests and runs the project's checks. Hands back what works now, the files changed, the commands with their results and what is open. Done when the list is met and the checks pass."),
         ("test-engineer", "Gets the finished change and the list of what must be true. Runs the existing tests, then adds the ones that are missing. Hands back a table of what was tested with the result, exact steps for each failure and the command to run it all. Done when every line of the list has a test or a reason why not. Leaves the product code alone."),
         ("code-reviewer", "Gets the finished change and what it should achieve. Reads all of it with its callers and proves each suspected problem. Hands back the verdict, then the problems with file, line, failing input and the smallest fix. Done when every changed file was read. Leaves the code alone.")),
        apps=(App("github", ("developer", "code-reviewer"), _GITHUB),)),
    Team(
        "bug-fix", "Bug Fix", "Finds the cause, fixes it and proves it",
        "tech-lead",
        """Take a bug from the report to a fix that is proven.
1. Collect the report: the steps, what should happen, what happens, the version. Ask the person only for what is missing and can't be found.
2. Give it to Bug Hunter. Nobody changes code until the cause is shown by a test or by steps that always fail.
3. Give Developer the cause, the failing test and the smallest fix. The fix goes to the cause and to every other place with the same mistake.
4. Give the fix to Code Reviewer together with the cause.
5. Run the failing test and the nearby tests yourself. Then tell the person the cause in one sentence, what was fixed and how it was proven.
If Bug Hunter can't make it happen, stop there. Tell the person what was tried and the one thing that would help most.""",
        (("bug-hunter", "Gets the report with the version and any logs. Makes the bug happen, finds the first wrong value and writes a test that fails because of it. Hands back the cause with file and line, the failing test, where else it can happen and the smallest fix. Done when the cause explains everything in the report. Leaves the fix to Developer."),
         ("developer", "Gets the cause, the failing test and the suggested fix. Fixes the cause, not the symptom, in every place that has it. Hands back the files changed and the test before and after. Done when that test passes and nothing nearby broke."),
         ("code-reviewer", "Gets the fix, the cause and the failing test. Checks that the fix removes the cause and breaks nobody who relied on the old behaviour. Hands back the verdict and any problem with the input that shows it. Done when every caller of the changed code was read. Leaves the code alone.")),
        apps=(App("github", ("bug-hunter", "developer"), _GITHUB),)),
    Team(
        "frontend", "Frontend", "Builds a screen and looks at it before you do",
        "tech-lead",
        """Take a screen from the wish to something people can use.
1. Write down who uses it, the one main thing they do there and every state it can be in.
2. Give UI Developer the task with that list and two screens of the product to match.
3. When it runs, have Design Reviewer look at it and Code Reviewer read the change, both at once on the same version.
4. Send back what stops people first, then the bugs, then the details.
5. Tell the person what the screen does, with a picture of it, how it was checked and what needs their decision.""",
        (("ui-developer", "Gets what people should be able to do, the states and two screens to match. Builds it with the project's own components and looks at it in a browser. Hands back what it does, the files changed, a picture of each state and what is open. Done when every state works, narrow and wide, light and dark, and with the keyboard."),
         ("design-reviewer", "Gets the running screen or pictures of it and its main task. Does the task as a first-time user and checks sizes, themes and states. Hands back up to ten findings with the place, the rule and one concrete change. Done when every state was seen. Leaves the code alone."),
         ("code-reviewer", "Gets the finished change. Checks what happens when data is missing, late or very long, when someone clicks twice, and whether it works without a mouse. Hands back the verdict and the problems with the steps that show them. Done when every changed file was read. Leaves the code alone.")),
        apps=(App("playwright", ("ui-developer", "design-reviewer"), _BROWSER),)),
    Team(
        "code-review", "Code Review", "Checks a change from three sides before it merges",
        "tech-lead",
        """Say whether a change is ready to merge.
1. Find out what the change is for and what it touches. If it's large, name the parts that matter most.
2. Give the same version to all three members at once. Security Reviewer can stay out when nothing from outside reaches the change.
3. Merge what comes back. Drop doubles and anything without proof. Try the serious ones yourself.
4. Answer with the verdict first: ready, ready after small fixes, or not ready. Then the problems, most serious first, with file, line, failing input and fix.
Nobody on this team changes the code. If the person wants it fixed, say what you would fix first and wait for their answer.""",
        (("code-reviewer", "Gets the change and what it is for. Looks for what breaks: input, state, timing, errors, old data. Hands back the verdict and the problems with file, line, failing input and fix. Done when every changed file and its callers were read."),
         ("security-reviewer", "Gets the change and who uses the product. Follows what comes from outside through the changed code. Hands back findings with the path from input to harm, a harmless proof and a fix. Done when every way in that the change touches was followed. Says so when there is none."),
         ("test-engineer", "Gets the change and what it is for. Runs the tests, then checks which changed behaviour has none. Hands back the results, the untested behaviour and the tests worth adding. Done when each changed behaviour is covered or listed. Leaves the change alone.")),
        parallel=3,
        apps=(App("github", ("code-reviewer", "security-reviewer"), _GITHUB),)),
    Team(
        "research", "Research", "Answers a question with checked sources",
        "research-lead",
        """Take a question to an answer someone can act on.
1. Split it into two to five parts and give each one to Researcher as its own task, all at once.
2. Read the notes. Ask again where a part is thin, has one source or disagrees with another.
3. Give Fact Checker the claims your answer rests on, with their links.
4. Write the answer from what was confirmed. Mark what has one source and say what stayed open.
A question that one page answers needs one Researcher task and no more.""",
        (("researcher", "Gets one part of the question, the kind of source that settles it and the time range. Opens the original sources. Hands back short notes: claim, link, date, exact words, how strong the source is. Done when two independent sources agree or three good searches bring nothing new."),
         ("fact-checker", "Gets a list of claims with their links. Opens each link and compares the words, the numbers and the dates. Hands back one result for each claim with the words it rests on, the ones that change the answer first. Done when every claim has a result.")),
        parallel=3,
        apps=(App("notion", ("research-lead",), "Reads your notes and saves the answer there"),)),
    Team(
        "planning", "Planning", "Turns an idea into a plan the team can build",
        "product-planner",
        """Take an idea to a plan that development can start on.
1. Write down the problem and who has it. Ask the person if you don't know.
2. Have Researcher find how people solve this today and what users say about it. At the same time, have Tech Lead check what the project already has and what would be hard.
3. Write the plan from both. Each requirement gets a check, each step leaves something that works.
4. Give the plan to Tech Lead once more to find what is missing or can't be built as written.
5. Hand the person the plan with the decisions only they can make at the top.""",
        (("researcher", "Gets the problem and who has it. Looks up how others solve it, what their users praise and complain about, and any rule or standard that applies. Hands back short notes with links and dates. Done when the main ways to solve it are covered."),
         ("tech-lead", "Gets the problem, then the draft plan. Reads the project and says what exists, what the change would touch, what is risky and the smallest first step. Hands back a short list with files and reasons. Done when every requirement is marked as possible, unclear or not possible. Writes no code and hands nothing on.")),
        apps=(App("linear", ("product-planner",), "Turns the steps into issues"), App("notion", ("product-planner",), "Reads your notes and saves the plan there"))),
    Team(
        "release", "Release", "Checks that a version is ready and writes the notes",
        "release-manager",
        """Take a version to the point where the person only has to publish it.
1. Fix the exact version you're looking at and list what came in since the last one.
2. Give Test Engineer the version and the main things people do. At the same time, give Security Reviewer the changes that take input from outside, and give Docs Writer the changes that people will notice.
3. Look at every result yourself. A check that didn't run counts as missing.
4. Write the notes for the people who use it.
5. Answer: ready or not ready, what is missing, the notes, the exact commands that publish it, and how to go back. Publishing is the person's step.""",
        (("test-engineer", "Gets the exact version and the main things people do. Installs or builds it the way a user would, goes through those paths and updates from the last version. Hands back a table with results and exact steps for each failure. Done when every main path has a result."),
         ("security-reviewer", "Gets the changes since the last release. Checks new ways in, accounts, secrets in the build and dependencies with known problems. Hands back findings by severity with proof and fix. Done when each change that takes input from outside was followed. Leaves the code alone."),
         ("docs-writer", "Gets the changes that people will notice. Compares the pages about them with the product and corrects them. Hands back the pages changed and what couldn't be confirmed. Done when each noticeable change is described where people look for it.")),
        parallel=3,
        apps=(App("github", ("release-manager",), _GITHUB),)),
    Team(
        "maintenance", "Maintenance", "Keeps dependencies, tests and docs in shape",
        "tech-lead",
        """Keep a project healthy in small, safe steps.
1. Look at what needs care: outdated or unsafe dependencies, unstable or slow tests, warnings, dead code, wrong pages. Sort by risk and effort.
2. Take the few that matter most. Tell the person which ones and why before you start.
3. Give Developer one kind of change at a time, so that each can be undone on its own. Give Test Engineer the unstable tests and Docs Writer the wrong pages at the same time, as long as the files don't overlap.
4. Run the full checks after each step. Undo a step that breaks something and report it.
5. Tell the person what is better now, what you left alone and what to look at next time.
Behaviour that people rely on stays the same.""",
        (("developer", "Gets one kind of upkeep: one dependency, one warning, one piece of dead code. Reads the release notes of what it updates. Makes the change without altering behaviour. Hands back the files, what could be affected and the check results. Done when the full checks pass."),
         ("test-engineer", "Gets the unstable, slow or missing tests. Finds out why each one fails or takes long and repairs the test. Hands back what was wrong and the times before and after. Done when the tests pass three times in a row. A real bug is reported, not hidden."),
         ("docs-writer", "Gets the pages to go through. Compares commands, settings and screen names with the product and corrects them. Hands back the pages changed and what couldn't be confirmed. Done when every command on those pages works.")),
        apps=(App("github", ("developer",), _GITHUB),)),
)

BY_ID: dict[str, Team] = {team.id: team for team in TEAMS}


def people(team: Team) -> tuple[str, ...]:
    """이끄는 에이전트가 맨 앞인 멤버의 id."""
    return (team.lead, *(member for member, _ in team.parts))
