# Security Policy

## Reporting a vulnerability

Please report security problems privately through GitHub: open the **Security** tab of this repository and choose **Report a vulnerability**. Only the maintainers can read the report.

Do not open a public issue, pull request or discussion for a vulnerability, and do not include working exploit details anywhere public.

A useful report says:

- what is affected (the version or commit, and the operating system),
- how to reproduce it, step by step,
- what an attacker could do with it.

We will acknowledge the report and keep you informed while we work on a fix. Tell us if you would like to be credited when the fix is published.

## Supported versions

Fixes go to the latest `main`. There are no separately maintained release branches.

## Scope

Nabla runs on your own machine and starts the agent command-line tools and model APIs you connect to it. Reports about how Nabla stores credentials, which network requests it accepts, how it isolates the agents it starts, and how it guards paid model calls are especially welcome. Problems in the agent tools or model providers themselves belong to their vendors.
