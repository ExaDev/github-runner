#!/usr/bin/env bash
# Raises a notification when the runner fleet has been down for longer than a window, and a recovery note when it is back. Reads the fleet-health.json the heartbeat publishes to its gist (see scripts/heartbeat.sh) and never touches the cluster, so it can run anywhere that reaches api.github.com: a scheduled GitHub Actions workflow on a GitHub-hosted runner (examples/fleet-alert/fleet-alert.yml) or cron on a host outside the fleet. It must not run only inside the cluster it watches, because it could not then report that the cluster is down.
#
# An outage is any of these holding for at least FLEET_ALERT_AFTER_SECONDS:
# - the heartbeat has not published for that long (the heartbeat pod, the cluster or the gist write is down);
# - a control-plane server node has not been Ready for that long, other than one memory-pressure regrading has stepped down on purpose (the heartbeat publishes its regrade_level), which is not Ready by design;
# - the heartbeat has not vouched for the fleet for that long (a scale set missing or without a listener, no ready ARC controller, no Ready node, runner pods that cannot be scheduled).
# The onset of the last two is recorded by the heartbeat itself (unhealthy_since, and since on each entry of not_ready_nodes), so this script keeps no clock of its own. An alert fires once per outage, not on every pass, and a recovery note follows when every condition has cleared.
#
# A runner pod killed for running out of memory (the heartbeat's oom_kills) is announced too, apart from outages, while the latest kill is younger than FLEET_ALERT_OOM_WINDOW_SECONDS: in its own issue, closed once the window has passed with no further kill, and as one `oom_kill` webhook for each new latest kill. A heartbeat that publishes no oom_kills, or null because it could not read the record, announces none.
#
# Delivery is any of these, independently:
# - an issue in FLEET_ALERT_ISSUE_REPO (owner/repo): opened when the outage begins and found again by a hidden marker in its body, so the open issue is the record that this outage has been announced; closed with a comment on recovery. Needs FLEET_ALERT_ISSUE_TOKEN with permission to read and write issues in that repository (a workflow's own GITHUB_TOKEN with `issues: write` is enough for the repository the workflow lives in). The heartbeat's gist token cannot do this, since a gist-scoped token carries no repository permission.
# - a JSON POST to FLEET_ALERT_WEBHOOK_URL, which needs FLEET_ALERT_STATE_FILE to remember that the outage was announced (the file holds only whether it is firing).
# With neither set the script evaluates and prints the outage state and delivers nothing, which is also how to try it.
#
# Environment:
# - FLEET_ALERT_GIST_ID: the heartbeat gist (default: HEARTBEAT_GIST_ID). A secret gist is readable by its id alone, as runner-fallback-action reads it, so no token is needed to read it.
# - FLEET_ALERT_GIST_TOKEN: optional token sent when reading the gist, only to lift the unauthenticated rate limit that GitHub-hosted runners share.
# - FLEET_ALERT_HEALTH_FILE: the gist file holding the health document (default fleet-health.json, as the heartbeat's HEALTH_GIST_FILE).
# - FLEET_ALERT_AFTER_SECONDS: the window (default 900, longer than the heartbeat's own 600 second window, so a missed tick or a rebooting node does not alert).
# - FLEET_ALERT_OOM_WINDOW_SECONDS: how recent an out-of-memory kill must be to be announced (default 3600, well over a scheduled pass's usual delay).
# - FLEET_ALERT_API_URL: GitHub's API root (default https://api.github.com).
# Exit status: 0 when the pass finished (whether or not an outage is firing), 1 when the health document could not be read or understood or a delivery failed. A failed delivery is not recorded, so the next pass tries again.
set -euo pipefail

gist_id="${FLEET_ALERT_GIST_ID:-${HEARTBEAT_GIST_ID:-}}"
gist_token="${FLEET_ALERT_GIST_TOKEN:-}"
health_file="${FLEET_ALERT_HEALTH_FILE:-fleet-health.json}"
after="${FLEET_ALERT_AFTER_SECONDS:-900}"
oom_window="${FLEET_ALERT_OOM_WINDOW_SECONDS:-3600}"
api="${FLEET_ALERT_API_URL:-https://api.github.com}"
issue_repo="${FLEET_ALERT_ISSUE_REPO:-}"
issue_token="${FLEET_ALERT_ISSUE_TOKEN:-}"
webhook_url="${FLEET_ALERT_WEBHOOK_URL:-}"
state_file="${FLEET_ALERT_STATE_FILE:-}"

# Identifies the issue this script owns. Hidden in the body so a person can retitle the issue without the next pass opening a second one.
marker='<!-- github-runner-fleet-alert -->'
issue_title='Runner fleet is down'
oom_marker='<!-- github-runner-oom-alert -->'
oom_title='Runners killed for running out of memory'

die() {
  echo "fleet-alert: $*" >&2
  exit 1
}

[ -n "$gist_id" ] || die "FLEET_ALERT_GIST_ID (or HEARTBEAT_GIST_ID) must be set"
[[ "$after" =~ ^[0-9]+$ ]] || die "FLEET_ALERT_AFTER_SECONDS must be a whole number of seconds, got '${after}'"
[[ "$oom_window" =~ ^[0-9]+$ ]] || die "FLEET_ALERT_OOM_WINDOW_SECONDS must be a whole number of seconds, got '${oom_window}'"
if [ -n "$issue_repo" ]; then
  [[ "$issue_repo" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || die "FLEET_ALERT_ISSUE_REPO must be owner/repo, got '${issue_repo}'"
  [ -n "$issue_token" ] || die "FLEET_ALERT_ISSUE_TOKEN must be set to deliver to FLEET_ALERT_ISSUE_REPO"
fi
if [ -n "$webhook_url" ]; then
  [[ "$webhook_url" =~ ^https?://[^[:space:]\"\\]+$ ]] || die "FLEET_ALERT_WEBHOOK_URL must be an http(s) URL"
  [ -n "$state_file" ] || die "FLEET_ALERT_STATE_FILE must be set to deliver to FLEET_ALERT_WEBHOOK_URL, so an outage is announced once"
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# One HTTP request. The URL and token go to curl on stdin as a config, never on its command line, so neither shows in a process listing (a webhook URL is itself a secret). Prints the response body; a non-2xx status fails. Usage: request METHOD URL TOKEN [BODY_FILE].
request() {
  local method="$1" url="$2" token="$3" body="${4:-}"
  {
    printf 'url = "%s"\n' "$url"
    printf 'request = "%s"\n' "$method"
    printf 'fail\nsilent\nshow-error\n'
    printf 'header = "Accept: application/vnd.github+json"\n'
    if [ -n "$token" ]; then
      printf 'header = "Authorization: Bearer %s"\n' "$token"
    fi
    if [ -n "$body" ]; then
      printf 'header = "Content-Type: application/json"\n'
      printf 'data-binary = "@%s"\n' "$body"
    fi
  } | curl -K -
}

gist="$(request GET "${api}/gists/${gist_id}" "$gist_token")" || die "could not read gist ${gist_id}"
health="$(jq -c --arg file "$health_file" '.files[$file].content // empty | fromjson' <<< "$gist" 2>/dev/null)" || true
[ -n "$health" ] || die "gist ${gist_id} has no readable ${health_file}"
# A heartbeat that predates the onset fields cannot be judged against a window, so say so rather than never alerting.
if ! jq -e 'type == "object" and (.at | type == "string") and (.healthy | type == "boolean") and (.not_ready_nodes | type == "array") and (.healthy or (.unhealthy_since | type == "string"))' <<< "$health" >/dev/null 2>&1; then
  die "${health_file} lacks at, healthy, not_ready_nodes or unhealthy_since: update the heartbeat image"
fi

now="$(date +%s)"
conditions="$(jq -c --argjson now "$now" --argjson after "$after" '
  def age: $now - (. | fromdateiso8601);
  if (.at | age) >= $after then
    [{kind: "heartbeat_stale", detail: "the heartbeat has not published since \(.at)", since: .at}]
  else
    [ (.not_ready_nodes[] | select(.control_plane and (.regrade_level == null) and (.since | age) >= $after)
        | {kind: "server_not_ready", detail: "server node \(.node) is not Ready", since: .since}),
      (select((.healthy | not) and (.unhealthy_since | age) >= $after)
        | {kind: "fleet_not_vouched", detail: "the heartbeat is not vouching for the fleet: \(.reasons | join("; "))", since: .unhealthy_since}) ]
  end' <<< "$health")"
firing=false
if [ "$(jq 'length' <<< "$conditions")" -gt 0 ]; then
  firing=true
fi
checked_at="$(jq -r '.at' <<< "$health")"
if [ "$firing" = true ]; then
  jq -r '.[] | "firing: \(.detail) (since \(.since))"' <<< "$conditions"
else
  echo "no outage lasting at least ${after}s"
fi

oom_at="$(jq -r '.oom_kills.latest_at // empty' <<< "$health")"
oom_firing=false
oom_detail=""
if [ -n "$oom_at" ] && [ "$(jq -n --arg at "$oom_at" --argjson now "$now" --argjson window "$oom_window" '$now - ($at | fromdateiso8601) < $window')" = true ]; then
  oom_firing=true
  oom_detail="$(jq -r '.oom_kills | "a runner pod was killed for running out of memory at \(.latest_at) (\(.latest_cause), memory limit \(.latest_limit // "none")); the oom-kills ConfigMap in the platform namespace names the scale set, repository and job"' <<< "$health")"
  echo "firing: ${oom_detail}"
fi

failed=false

# Prints the number of the open issue carrying the marker, or nothing.
find_issue() {
  local marker="$1" page=1 found="" listing
  while true; do
    listing="$(request GET "${api}/repos/${issue_repo}/issues?state=open&per_page=100&page=${page}" "$issue_token")" || return 1
    found="$(jq -r --arg marker "$marker" '[.[] | select((.pull_request | not) and ((.body // "") | contains($marker)))][0].number // empty' <<< "$listing")"
    if [ -n "$found" ] || [ "$(jq 'length' <<< "$listing")" -lt 100 ]; then
      break
    fi
    page=$((page + 1))
  done
  printf '%s' "$found"
}

close_issue() {
  local found="$1" comment="$2"
  jq -n --arg body "$comment" '{body: $body}' > "$work/comment.json"
  request POST "${api}/repos/${issue_repo}/issues/${found}/comments" "$issue_token" "$work/comment.json" >/dev/null || return 1
  echo '{"state": "closed", "state_reason": "completed"}' > "$work/close.json"
  request PATCH "${api}/repos/${issue_repo}/issues/${found}" "$issue_token" "$work/close.json" >/dev/null || return 1
  echo "closed issue ${found} in ${issue_repo}"
}

deliver_issue() {
  local found
  found="$(find_issue "$marker")" || return 1
  if [ "$firing" = true ] && [ -z "$found" ]; then
    jq -n --arg title "$issue_title" --arg marker "$marker" --argjson conditions "$conditions" --arg checked "$checked_at" --argjson after "$after" \
      '{title: $title, body: ($marker + "\n\nThe runner fleet has been down for at least \($after) seconds, as of the heartbeat of \($checked).\n\n" + ($conditions | map("- \(.detail) (since \(.since))") | join("\n")) + "\n\nThis issue closes itself, with a comment, when every condition has cleared.")}' > "$work/issue.json"
    request POST "${api}/repos/${issue_repo}/issues" "$issue_token" "$work/issue.json" >/dev/null || return 1
    echo "opened an issue in ${issue_repo}"
  elif [ "$firing" = false ] && [ -n "$found" ]; then
    close_issue "$found" "The fleet has recovered: no condition was holding at the heartbeat of ${checked_at}."
  fi
}

deliver_oom_issue() {
  local found
  found="$(find_issue "$oom_marker")" || return 1
  if [ "$oom_firing" = true ] && [ -z "$found" ]; then
    jq -n --arg title "$oom_title" --arg marker "$oom_marker" --arg detail "$oom_detail" --argjson window "$oom_window" \
      '{title: $title, body: ($marker + "\n\n" + $detail + ".\n\nThis issue closes itself once \($window) seconds pass without another kill.")}' > "$work/oom-issue.json"
    request POST "${api}/repos/${issue_repo}/issues" "$issue_token" "$work/oom-issue.json" >/dev/null || return 1
    echo "opened an out-of-memory issue in ${issue_repo}"
  elif [ "$oom_firing" = false ] && [ -n "$found" ]; then
    close_issue "$found" "No runner pod has been killed for running out of memory in the last ${oom_window} seconds, as of the heartbeat of ${checked_at}."
  fi
}

# The state file records what has been announced: whether an outage is firing, and the latest out-of-memory kill.
remember() {
  local previous='{}'
  [ ! -s "$state_file" ] || previous="$(cat "$state_file")"
  jq -c "$@" <<< "$previous" > "${state_file}.tmp"
  mv "${state_file}.tmp" "$state_file"
}

deliver_oom_webhook() {
  local announced=""
  [ "$oom_firing" = true ] || return 0
  if [ -s "$state_file" ]; then
    announced="$(jq -r '.oom_at // empty' "$state_file")" || return 1
  fi
  [ "$oom_at" != "$announced" ] || return 0
  jq -n --arg text "$oom_detail" --arg at "$checked_at" --argjson oom "$(jq -c .oom_kills <<< "$health")" \
    '{event: "oom_kill", text: $text, oom_kills: $oom, heartbeat_at: $at}' > "$work/oom-webhook.json"
  request POST "$webhook_url" "" "$work/oom-webhook.json" >/dev/null || return 1
  # shellcheck disable=SC2016 # a jq program
  remember --arg at "$oom_at" '.oom_at = $at'
  echo "sent the oom_kill webhook"
}

deliver_webhook() {
  local announced=false
  if [ -s "$state_file" ]; then
    announced="$(jq -r '.firing == true' "$state_file")" || return 1
  fi
  if [ "$firing" = "$announced" ]; then
    return 0
  fi
  local event=resolved
  local text="The runner fleet has recovered."
  if [ "$firing" = true ]; then
    event=firing
    text="The runner fleet is down: $(jq -r 'map(.detail) | join("; ")' <<< "$conditions")"
  fi
  jq -n --arg event "$event" --arg text "$text" --argjson conditions "$conditions" --arg at "$checked_at" \
    '{event: $event, text: $text, conditions: $conditions, heartbeat_at: $at}' > "$work/webhook.json"
  request POST "$webhook_url" "" "$work/webhook.json" >/dev/null || return 1
  # shellcheck disable=SC2016 # a jq program
  remember --argjson firing "$firing" '.firing = $firing'
  echo "sent the ${event} webhook"
}

if [ -n "$issue_repo" ] && ! deliver_issue; then
  echo "fleet-alert: delivery to the issue repository failed" >&2
  failed=true
fi
if [ -n "$issue_repo" ] && jq -e 'has("oom_kills") and .oom_kills != null' <<< "$health" >/dev/null && ! deliver_oom_issue; then
  echo "fleet-alert: delivery of the out-of-memory issue failed" >&2
  failed=true
fi
if [ -n "$webhook_url" ] && ! deliver_oom_webhook; then
  echo "fleet-alert: delivery of the out-of-memory webhook failed" >&2
  failed=true
fi
if [ -n "$webhook_url" ] && ! deliver_webhook; then
  echo "fleet-alert: delivery to the webhook failed" >&2
  failed=true
fi
if [ -z "$issue_repo" ] && [ -z "$webhook_url" ]; then
  echo "no delivery configured: nothing sent"
fi

[ "$failed" = false ]
