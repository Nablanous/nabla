# Updates and your data

This page explains how Nabla updates, where it keeps your work on this computer, and what stays when you uninstall it.

## Update Nabla

Nabla looks for a new version when it starts, every four hours, and when you come back to its window. It never downloads or installs one by itself.

1. When there is a new version, an **Update available** icon appears at the bottom of the left rail. Select it.
2. Select **Update and restart**. The new version downloads while you keep working. Then Nabla closes, installs it and opens again.
3. If the update would stop something, such as a team run, it waits when the download is done. The card says **Update ready**. Select **Review and restart** to see what would stop, then choose **Stop and update** or **Later**.

Most chats do not hold an update. An agent that is working pauses, and goes on by itself once Nabla is open again. A question it asked you stays open, and a message it had not read yet reaches it then. Nabla asks you first when a chat waits for your approval, or when a message you sent waits in its queue for the next turn. Before closing, Nabla waits up to 90 seconds for running chats to finish their current step, and you can choose **Restart now** or **Cancel** while it waits.

An update stops the team runs you started in the app and closes open terminals. You can resume the runs afterwards. If you have unsaved work, Nabla first asks you to choose **Save**, **Discard** or **Cancel**. You can also update by opening the Windows installer (`nabla-windows-setup.exe`) yourself while Nabla is open. From version 0.7.12 on, the installer asks the same questions and waits for running chats in the same way. Close the Nabla window if you do not want to wait.

To look for a new version yourself, open **Settings › About** and select **Check for updates**.

If an update does not finish, see [Troubleshooting](troubleshooting.md#an-update-does-not-finish).

## Close Nabla

Closing the window quits Nabla. While it is closed, routines do not run, and your other computers and the people you work with cannot reach this one. If agents are still working, Nabla says what would stop and lets you choose **Stop and quit** or **Cancel**.

To keep the computer awake while agents work, open **Settings › Power** and turn on **Keep awake while agents work**.

## Where your data is

Your work stays on this computer, outside the folder Nabla is installed in, so an update never touches it. Paste a path into the address bar of File Explorer to open it.

| Folder | What is in it |
|---|---|
| `%LOCALAPPDATA%\Nabla\data` | your agents, teams, routines, memory, runs and logs, and the folders of projects you started empty in Workspace |
| `%LOCALAPPDATA%\Nabla\engine` | your conversations in Chat, the files you attached, the worktrees Chat made for you, the folder of chats without a project, and what Chat downloaded, such as speech models and the browser agents use, with its sign-ins |
| `%LOCALAPPDATA%\Nabla\labs` | the models you downloaded or trained in Labs |
| `%LOCALAPPDATA%\Nabla\browser` | the sign-ins and cookies of web pages you opened inside Nabla |
| `%LOCALAPPDATA%\Nabla\web-engine` | the same when you open Nabla itself in a browser such as Chrome |
| `%APPDATA%\Nabla` | the window's own settings |
| `%LOCALAPPDATA%\nabla-updater` | downloaded updates |

API keys, app sign-ins and the sign-in of your Nabla Account are not in these folders. They are in Windows Credential Manager. Some secrets are still there, such as the sign-ins of a few agents and the addresses of your Slack channels, so do not share these folders.

If you copy `Nabla\data` to another computer, your keys and sign-ins do not come with it. Save the keys and sign in again there.

## Uninstall

1. Quit Nabla.
2. In Windows, open **Settings**, then **Apps** and **Installed apps**. Find Nabla and select **Uninstall**.

This removes the app and its shortcuts and nothing else. If you install Nabla again, you continue where you left off.

## Remove your data too

Do this only when you are sure, because it cannot be undone.

1. In Nabla, open **Settings › API keys** and choose **Remove key** in the **⋯** menu of each saved key. If you are signed in to your Nabla Account, sign out too. What you leave there stays in Windows Credential Manager.
2. Copy the work you want to keep to another place. The next steps also delete the work in these folders:
   - `%LOCALAPPDATA%\Nabla\data\managed-projects` has the projects you started empty in Workspace. Your first project is usually one of them.
   - `%LOCALAPPDATA%\Nabla\engine\nabla` has the files of chats without a project.
   - `%LOCALAPPDATA%\Nabla\engine\worktrees` has copies of your projects. An agent may have left changes there that nobody committed.
3. Uninstall Nabla as above.
4. Open PowerShell and run the lines below. They first remove the links that lead to your real sign-ins, such as `.codex` and `.kimi-code` in your user folder, and then delete Nabla's folders. A plain delete could follow a link and delete those sign-ins.

```powershell
function Remove-Links([string]$dir) {
  foreach ($item in ([IO.DirectoryInfo]$dir).GetFileSystemInfos()) {
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
      if ($item -is [IO.DirectoryInfo]) { [IO.Directory]::Delete($item.FullName, $false) } else { [IO.File]::Delete($item.FullName) }
    } elseif ($item -is [IO.DirectoryInfo]) { Remove-Links $item.FullName }
  }
}
foreach ($dir in "$env:LOCALAPPDATA\Nabla", "$env:APPDATA\Nabla", "$env:LOCALAPPDATA\nabla-updater") {
  if (Test-Path -LiteralPath $dir) { Remove-Links $dir; Remove-Item -LiteralPath $dir -Recurse -Force }
}
```

Agents such as Claude Code and Codex are separate programs. They stay installed and signed in.
