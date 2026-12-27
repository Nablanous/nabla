//! `nabla rate <run_id> <1-5> [코멘트]` — `POST /api/runs/{id}/rating`. run.json 은 서버가 고친다(이 판은 `runs/` 를 쓰지 않는다 — 불변식 5).

use serde_json::{Value, json};

use super::{Ctx, err_line, out};
use crate::api::{ApiError, seg};
use crate::cli::RateArgs;
use crate::exit::Exit;

pub async fn rate(args: RateArgs, ctx: &Ctx) -> Exit {
    let run_id = args.run_id.strip_prefix("run_").unwrap_or(&args.run_id).to_string();
    let api = match ctx.api() {
        Ok(api) => api,
        Err(exit) => return exit,
    };
    let body = json!({"rating": args.rating, "comment": args.comment.map(Value::String).unwrap_or(Value::Null)});
    match api.post(&format!("/api/runs/{}/rating", seg(&run_id)), &body).await {
        Ok(_) => {
            out("saved");
            Exit::Ok
        }
        Err(ApiError::Status { status: 404, .. }) => {
            err_line(&format!("✗ run '{run_id}' not found"));
            Exit::Usage
        }
        Err(ApiError::Unreachable(why)) => {
            err_line(&format!("✗ {why} — rating a run needs the Nabla server"));
            Exit::Usage
        }
        Err(ApiError::Refused(why)) => {
            err_line(&format!("✗ {why}"));
            Exit::Usage
        }
        Err(err) => {
            err_line(&format!("✗ Could not save the rating: {err}"));
            Exit::Failed
        }
    }
}
