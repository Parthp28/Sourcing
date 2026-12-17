/**
 * @OnlyCurrentDoc
 *
 * Sourcing job alerts: a Google Apps Script bound to the sourcing Google Sheet.
 *
 * Hourly (installable time-driven trigger), it emails the sheet owner one combined message listing
 * rows the scanner added with Discovery = "New" and Classification HIGH or MEDIUM that were not
 * emailed before, HIGH first. REVIEW, Baseline, historical rows and availability changes are never
 * emailed; when nothing qualifies, no email is sent.
 *
 * State: one script property per emailed Job Key ("notified:<key>" -> ISO time). A key is recorded
 * only after the email was accepted, so a failed send is retried next hour. Candidates must have
 * been discovered within ELIGIBLE_DAYS, and keys are remembered for RETAIN_DAYS (longer), so a
 * job is never emailed twice. A script lock prevents overlapping executions. The script only reads
 * the sheet; it never edits cells.
 *
 * No addresses or identifiers are stored here: the recipient is the account that installed the
 * trigger (Session.getEffectiveUser), and the sheet is the one the script is bound to.
 *
 * Run setup() once from the Apps Script editor: it installs the hourly trigger and sends a
 * clearly labelled test email.
 *
 * Permissions (detected by the editor; @OnlyCurrentDoc limits sheet access to this spreadsheet):
 *   view this spreadsheet, send email as you, manage this script's triggers, see your email address.
 */

var CONFIG = {
  PRIORITIES: ['HIGH', 'MEDIUM'],
  ELIGIBLE_DAYS: 14,
  RETAIN_DAYS: 45,
  MAX_PER_EMAIL: 150,
  PREFIX: 'notified:',
  HANDLER: 'notifyNewJobs'
};

var COLUMNS = {
  company: 'Company', title: 'Role', location: 'Location', discovered: 'Discovered',
  link: 'Apply Link', key: 'Job Key', priority: 'Classification', employment: 'Employment Type',
  discovery: 'Discovery'
};

/** Trigger entry point. */
function notifyNewJobs() {
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) {
    console.log('another notification run is active; skipping');
    return 0;
  }
  try {
    return runCycle_(new Date());
  } finally {
    lock.releaseLock();
  }
}

/** One-time setup: hourly trigger (no duplicates) and a labelled test email. */
function setup() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === CONFIG.HANDLER) ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger(CONFIG.HANDLER).timeBased().everyHours(1).create();
  sendTestEmail();
  console.log('hourly trigger installed; test email sent');
}

/** Sends a [TEST] email previewing the current pending jobs without marking them as emailed. */
function sendTestEmail() {
  var ss = SpreadsheetApp.getActive();
  var pending = selectJobs_(readRows_(ss.getSheets()[0]), PropertiesService.getScriptProperties().getProperties(),
                            new Date());
  var msg = buildEmail_(pending.slice(0, 5), ss.getUrl(), {test: true, pendingTotal: pending.length});
  MailApp.sendEmail({to: recipient_(), subject: msg.subject, body: msg.text, htmlBody: msg.html});
}

/** Logs what the next run would send, without sending or recording anything. */
function previewPending() {
  var jobs = selectJobs_(readRows_(SpreadsheetApp.getActive().getSheets()[0]),
                         PropertiesService.getScriptProperties().getProperties(), new Date());
  console.log(jobs.length + ' pending: ' + JSON.stringify(countBy_(jobs, 'priority')));
  return jobs.length;
}

function runCycle_(now) {
  var ss = SpreadsheetApp.getActive();
  var props = PropertiesService.getScriptProperties();
  var state = props.getProperties();
  var jobs = selectJobs_(readRows_(ss.getSheets()[0]), state, now).slice(0, CONFIG.MAX_PER_EMAIL);
  if (jobs.length) {
    var msg = buildEmail_(jobs, ss.getUrl(), {});
    MailApp.sendEmail({to: recipient_(), subject: msg.subject, body: msg.text, htmlBody: msg.html});
    var stamp = now.toISOString();
    var add = {};
    jobs.forEach(function (j) { add[CONFIG.PREFIX + j.key] = stamp; });
    props.setProperties(add, false);
  }
  pruneState_(props, state, now);
  console.log('emailed ' + jobs.length + ' job(s)');
  return jobs.length;
}

function recipient_() {
  var email = Session.getEffectiveUser().getEmail();
  if (!email) throw new Error('cannot determine the recipient (effective user has no email)');
  return email;
}

/** Reads the first sheet into row objects; the application URL comes from the HYPERLINK formula. */
function readRows_(sheet) {
  var range = sheet.getDataRange();
  var values = range.getDisplayValues();
  if (values.length < 2) return [];
  var header = values[0].map(function (h) { return String(h).trim(); });
  var idx = {};
  Object.keys(COLUMNS).forEach(function (name) {
    idx[name] = header.indexOf(COLUMNS[name]);
    if (idx[name] < 0) throw new Error('sheet column missing: ' + COLUMNS[name]);
  });
  var linkRange = sheet.getRange(1, idx.link + 1, values.length, 1);
  var formulas = linkRange.getFormulas();
  var rich = linkRange.getRichTextValues();
  // Discovered holds real date-times (Pacific wall time); older rows hold "... PST" text.
  var discovered = sheet.getRange(1, idx.discovered + 1, values.length, 1).getValues();
  var tz = sheet.getParent().getSpreadsheetTimeZone();
  var rows = [];
  for (var i = 1; i < values.length; i++) {
    var v = values[i];
    var key = String(v[idx.key]).trim();
    if (!key) continue;
    rows.push({
      key: key, company: v[idx.company], title: v[idx.title], location: v[idx.location],
      discovered: discoveredText_(discovered[i][0], v[idx.discovered], tz),
      discoveredAt: discoveredTime_(discovered[i][0], v[idx.discovered]),
      priority: String(v[idx.priority]).trim().toUpperCase(),
      employment: v[idx.employment], discovery: String(v[idx.discovery]).trim(),
      url: urlFrom_(formulas[i][0], rich[i][0] && rich[i][0].getLinkUrl(), v[idx.link])
    });
  }
  return rows;
}

function discoveredText_(value, display, tz) {
  if (value instanceof Date) return Utilities.formatDate(value, tz, 'yyyy-MM-dd HH:mm:ss') + ' PT';
  return String(display || '');
}

function discoveredTime_(value, display) {
  if (value instanceof Date) return value.getTime();
  return parsePacific_(display);
}

function urlFrom_(formula, richLink, display) {
  var m = /^=HYPERLINK\(\s*"([^"]+)"/i.exec(formula || '');
  if (m) return m[1];
  if (richLink) return richLink;
  return /^https?:\/\//i.test(display || '') ? display : '';
}

/** Pure selection: New HIGH/MEDIUM rows, not yet emailed, discovered within the window. */
function selectJobs_(rows, state, now) {
  var oldest = now.getTime() - CONFIG.ELIGIBLE_DAYS * 86400000;
  var seen = {};
  var out = rows.filter(function (r) {
    if (r.discovery !== 'New' || CONFIG.PRIORITIES.indexOf(r.priority) < 0) return false;
    if (!r.key || seen[r.key] || state[CONFIG.PREFIX + r.key]) return false;
    var t = r.discoveredAt !== undefined ? r.discoveredAt : parsePacific_(r.discovered);
    if (t !== null && t < oldest) return false;
    seen[r.key] = true;
    return true;
  });
  out.sort(function (a, b) {
    var p = CONFIG.PRIORITIES.indexOf(a.priority) - CONFIG.PRIORITIES.indexOf(b.priority);
    if (p) return p;
    return (b.discoveredAt || parsePacific_(b.discovered) || 0) - (a.discoveredAt || parsePacific_(a.discovered) || 0);
  });
  return out;
}

/** "2026-12-17 09:17:42 PST" (the scanner's format) -> epoch ms, else null. */
function parsePacific_(text) {
  var m = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2}) (PST|PDT)$/.exec(String(text || '').trim());
  if (!m) return null;
  var offsetHours = m[7] === 'PDT' ? 7 : 8;
  return Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4] + offsetHours, +m[5], +m[6]);
}

function pruneState_(props, state, now) {
  var cutoff = now.getTime() - CONFIG.RETAIN_DAYS * 86400000;
  Object.keys(state).forEach(function (k) {
    if (k.indexOf(CONFIG.PREFIX) === 0 && Date.parse(state[k]) < cutoff) props.deleteProperty(k);
  });
}

function countBy_(items, field) {
  var out = {};
  items.forEach(function (x) { out[x[field]] = (out[x[field]] || 0) + 1; });
  return out;
}

function esc_(s) {
  return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function buildEmail_(jobs, sheetUrl, opts) {
  var counts = countBy_(jobs, 'priority');
  var parts = CONFIG.PRIORITIES.filter(function (p) { return counts[p]; })
    .map(function (p) { return counts[p] + ' ' + p; });
  var test = opts && opts.test;
  var subject = test
    ? '[TEST] Sourcing job alerts are set up'
    : 'Sourcing: ' + parts.join(', ') + ' new job' + (jobs.length === 1 ? '' : 's');
  var intro = test
    ? 'TEST EMAIL. Job alerts are active: new HIGH and MEDIUM jobs will be emailed hourly. ' +
      (opts.pendingTotal ? 'Preview of ' + jobs.length + ' of ' + opts.pendingTotal +
        ' job(s) the next alert will include (not marked as sent):'
                         : 'No new HIGH or MEDIUM jobs are pending right now.')
    : jobs.length + ' new job' + (jobs.length === 1 ? '' : 's') + ' (HIGH first):';
  var text = [intro, ''];
  var html = ['<p>' + esc_(intro) + '</p>'];
  if (jobs.length) {
    html.push('<table cellpadding="6" style="border-collapse:collapse;font-family:Arial,sans-serif;font-size:13px">',
      '<tr style="background:#f1f3f4;text-align:left"><th>Priority</th><th>Company</th><th>Job</th>' +
      '<th>Location</th><th>Type</th><th>Discovered (PT)</th><th>Apply</th></tr>');
    jobs.forEach(function (j) {
      text.push('[' + j.priority + '] ' + j.company + ' - ' + j.title, '  ' + j.location + ' | ' +
        (j.employment || 'n/a') + ' | discovered ' + j.discovered, '  ' + (j.url || 'link missing; see sheet'), '');
      html.push('<tr style="border-top:1px solid #ddd"><td><b>' + esc_(j.priority) + '</b></td><td>' +
        esc_(j.company) + '</td><td>' + esc_(j.title) + '</td><td>' + esc_(j.location) + '</td><td>' +
        esc_(j.employment || 'n/a') + '</td><td>' + esc_(j.discovered) + '</td><td>' +
        (j.url ? '<a href="' + esc_(j.url) + '">Apply</a>' : 'see sheet') + '</td></tr>');
    });
    html.push('</table>');
  }
  text.push('Full tracker: ' + sheetUrl);
  html.push('<p><a href="' + esc_(sheetUrl) + '">Open the full tracker sheet</a></p>');
  return {subject: subject, text: text.join('\n'), html: html.join('\n')};
}
