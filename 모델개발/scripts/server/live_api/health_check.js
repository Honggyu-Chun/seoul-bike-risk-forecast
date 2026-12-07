// CycleOn service health record, run hidden every 5 minutes by a scheduled task (wscript //B).
// Reads the model API state file and the public status page; writes health\latest.json and
// appends one line to health\history.jsonl. No credentials are read or written.
var fso = new ActiveXObject("Scripting.FileSystemObject");
var root = fso.GetParentFolderName(WScript.ScriptFullName);
var healthDir = root + "\\health";
var stateFile = root + "\\runtime\\state.json";
var publicStatus = "https://cycleon.eunseop.com/api/status";

function readUtf8(path) {
    var s = new ActiveXObject("ADODB.Stream");
    s.Type = 2; s.Charset = "utf-8"; s.Open(); s.LoadFromFile(path);
    var text = s.ReadText(); s.Close();
    return text;
}
function field(text, name) {
    var m = new RegExp('"' + name + '"\\s*:\\s*("([^"]*)"|true|false|null|-?[0-9.]+)').exec(text);
    if (!m) return null;
    if (m[1].charAt(0) == '"') return m[2];
    if (m[1] == "null") return null;
    if (m[1] == "true") return true;
    if (m[1] == "false") return false;
    return Number(m[1]);
}
function parseIso(value) {
    var m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(\.\d+)?(Z|\+00:00)$/.exec(value || "");
    if (!m) return null;
    return Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]);
}
function pad(n) { return (n < 10 ? "0" : "") + n; }
function isoUtc(ms) {
    var d = new Date(ms);
    return d.getUTCFullYear() + "-" + pad(d.getUTCMonth() + 1) + "-" + pad(d.getUTCDate()) + "T" +
        pad(d.getUTCHours()) + ":" + pad(d.getUTCMinutes()) + ":" + pad(d.getUTCSeconds()) + "Z";
}
function q(value) {
    if (value === null || value === undefined) return "null";
    if (typeof value == "number" || typeof value == "boolean") return String(value);
    return '"' + String(value).replace(/[\\"]/g, "\\$&").replace(/[^\x20-\x7e]/g, "?") + '"';
}

var now = new Date().getTime();
var record = { checked_at: isoUtc(now) };
var problems = [];

// 1. Model API state file on the development environment.
try {
    var state = readUtf8(stateFile);
    var updated = parseIso(field(state, "updated_at"));
    record.local_status = field(state, "status");
    record.local_updated_age_s = updated === null ? null : Math.round((now - updated) / 1000);
    record.local_last_success_at = field(state, "last_success_at");
    record.local_predictions = field(state, "predictions");
    record.local_last_error = field(state, "last_error");
    if (updated === null || record.local_updated_age_s > 300) problems.push("local_feed_stale");
} catch (e) {
    record.local_status = null;
    problems.push("local_state_unreadable");
}

// 2. Public status page through the deployment server and the tunnel.
try {
    var http = new ActiveXObject("MSXML2.ServerXMLHTTP.6.0");
    http.setTimeouts(5000, 5000, 10000, 10000);
    http.open("GET", publicStatus, false);
    http.setRequestHeader("Cache-Control", "no-cache");
    http.send();
    record.public_http = http.status;
    var body = String(http.responseText);
    record.public_ai_available = field(body, "ai_available");
    record.public_status = field(body, "status");
    record.public_base_at = field(body, "base_at");
    if (http.status != 200) problems.push("public_http_" + http.status);
    else if (record.public_ai_available !== true) problems.push("ai_unavailable");
    else if (record.public_status != "ready" && new Date().getMinutes() >= 10) problems.push("not_ready_after_10min");
} catch (e) {
    record.public_http = null;
    problems.push("public_unreachable");
}

record.verdict = problems.length ? "alert" : "ok";
record.problems = problems.join(",");

var parts = [];
for (var k in record) parts.push(q(k) + ":" + q(record[k]));
var line = "{" + parts.join(",") + "}";

if (!fso.FolderExists(healthDir)) fso.CreateFolder(healthDir);
var out = fso.OpenTextFile(healthDir + "\\history.jsonl", 8, true, 0);
out.WriteLine(line); out.Close();
var latest = fso.CreateTextFile(healthDir + "\\latest.json", true, false);
latest.WriteLine(line); latest.Close();
WScript.Quit(0);
