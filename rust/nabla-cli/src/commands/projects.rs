//! `nabla projects list|add|show` — 서버 없이 `config/projects.json` 을 읽고 쓴다(파이썬 판과 같은 파일 · 잠금 · 글자).

use serde_json::Value;

use super::{Ctx, err_line, out};
use crate::cli::ProjectsCommand;
use crate::exit::Exit;
use crate::fsx::pretty_json;
use crate::projects::{self, AddOptions, project_line};
use crate::pystr::{py_str, truthy};

pub fn projects(command: ProjectsCommand, ctx: &Ctx) -> Exit {
    let Ok(root) = ctx.require_root() else { return Exit::Usage };
    match command {
        ProjectsCommand::List { all, json } => match projects::list_projects(root, all) {
            Ok(rows) => {
                if json {
                    out(&pretty_json(&Value::Array(rows), 2));
                } else if rows.is_empty() {
                    out("No projects. Register one with `nabla projects add <path>`.");
                } else {
                    out(&rows.iter().map(project_line).collect::<Vec<_>>().join("\n"));
                }
                Exit::Ok
            }
            Err(err) => {
                err_line(&format!("✗ Could not list projects: {err}"));
                Exit::Usage
            }
        },
        ProjectsCommand::Add { path, name, default_branch, worktree_root, setup_json, json } => {
            let setup = match setup_json.as_deref().map(projects::read_setup_file).transpose() {
                Ok(setup) => setup,
                Err(why) => {
                    err_line(&format!("✗ Could not add project: {why}"));
                    return Exit::Usage;
                }
            };
            match projects::add_project(root, &path, AddOptions { name, default_branch, worktree_root, setup }) {
                Ok(doc) => {
                    out(&if json { pretty_json(&doc, 2) } else { format!("Added project {}", project_line(&doc)) });
                    Exit::Ok
                }
                Err(err) => {
                    err_line(&format!("✗ Could not add project: {err}"));
                    Exit::Usage
                }
            }
        }
        ProjectsCommand::Show { project, json } => match projects::get_project(root, &project) {
            Ok(doc) => {
                if json {
                    out(&pretty_json(&doc, 2));
                } else {
                    let or = |key: &str, fallback: &str| {
                        let value = doc.get(key).unwrap_or(&Value::Null);
                        if truthy(value) { py_str(value) } else { fallback.to_string() }
                    };
                    let steps = doc.get("setup").and_then(Value::as_array).map_or(0, Vec::len);
                    out(&format!(
                        "{}\n  Default branch: {}\n  Worktree root: {}\n  Setup steps: {steps}",
                        project_line(&doc),
                        or("default_branch", "automatic"),
                        or("worktree_root", "next to each clone")
                    ));
                }
                Exit::Ok
            }
            Err(err) => {
                err_line(&format!("✗ Could not show project: {err}"));
                Exit::Usage
            }
        },
    }
}
