/**
 * Ryan's job application tracker: Google Apps Script bound to a Google Sheet.
 *
 * One-time setup (about 3 minutes):
 *   1. Create a blank Google Sheet (sheets.new) and name it "Job Applications".
 *   2. Extensions > Apps Script. Delete the sample code, paste this whole file, click Save.
 *   3. Choose the function "setup" in the toolbar and click Run. Approve the permissions
 *      (Advanced > Go to project > Allow). This builds the tabs, dropdowns, and colors.
 *   4. Deploy > New deployment > gear icon > Web app.
 *        Execute as: Me    Who has access: Anyone
 *      Click Deploy and copy the Web app URL (ends in /exec).
 *   5. In PowerShell (in the resume-agent folder):  python -m resume_tools sheet connect "<that URL>"
 *
 * Inbox tracking (no Claude): after updating this script, choose "setupInbox" in the toolbar and click Run once.
 * It asks for read-only Gmail access, then checks the inbox every morning at about 7 AM (in Google's cloud, even
 * when your PC is off): clear rejections, assessments, interview invites, and offers update Status here; emails it
 * can't classify go to the "Inbox Review" tab for `python -m resume_tools inbox` (local model) or for you.
 * It never sends, labels, archives, or deletes email (the read-only permission can't).
 *
 * The agent only ever appends/updates its own columns; edit Status, Interview Round, Next Step,
 * Notes, etc. yourself. "Last Update" refreshes automatically when you change Status or Round.
 */

const APPS = 'Applications';
const QUEUE = 'Job Queue';
const DASH = 'Dashboard';

const HEADERS = ['Job ID', 'Date Applied', 'Company', 'Role', 'Location', 'Status', 'Interview Round',
  'Last Update', 'Next Step', 'Next Step Date', 'Follow Up By', 'Days Since Update', 'Resume Base',
  'Cover Letter', 'Job Link', 'Source', 'Referral / Contact', 'Notes'];
const COL = Object.fromEntries(HEADERS.map((h, i) => [h, i + 1]));

const STATUSES = ['Applied', 'Online Assessment', 'Recruiter Screen', 'Technical Interview',
  'Final Round', 'Offer', 'Accepted', 'Rejected', 'Withdrawn', 'No Response'];
const STATUS_COLORS = {
  'Applied': '#e8eaed', 'Online Assessment': '#fef7e0', 'Recruiter Screen': '#e8f0fe',
  'Technical Interview': '#d2e3fc', 'Final Round': '#aecbfa', 'Offer': '#ceead6', 'Accepted': '#81c995',
  'Rejected': '#fad2cf', 'Withdrawn': '#f1f3f4', 'No Response': '#f1f3f4'};
const AGENT_FIELDS = ['Date Applied', 'Company', 'Role', 'Location', 'Resume Base', 'Cover Letter', 'Job Link', 'Source'];
const QUEUE_HEADERS = ['#', 'Company', 'Role', 'Location', 'Suggested Base', 'Posted', 'Flags', 'Why it fits', 'Link'];

// ------------------------------------------------------------------ setup
function setup() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const apps = sheetNamed_(ss, APPS);
  apps.getRange(1, 1, 1, HEADERS.length).setValues([HEADERS]).setFontWeight('bold')
    .setBackground('#202124').setFontColor('#ffffff');
  apps.setFrozenRows(1);
  apps.setFrozenColumns(3);
  apps.hideColumns(COL['Job ID']);
  const rows = Math.max(apps.getMaxRows() - 1, 999);
  const statusRange = apps.getRange(2, COL['Status'], rows, 1);
  statusRange.setDataValidation(SpreadsheetApp.newDataValidation().requireValueInList(STATUSES, true).build());
  apps.getRange(2, COL['Interview Round'], rows, 1).setDataValidation(
    SpreadsheetApp.newDataValidation().requireNumberBetween(0, 10).setAllowInvalid(false).build());
  ['Date Applied', 'Last Update', 'Next Step Date', 'Follow Up By'].forEach(h =>
    apps.getRange(2, COL[h], rows, 1).setNumberFormat('yyyy-mm-dd'));
  const letter = c => apps.getRange(1, c).getA1Notation().replace(/\d+/g, '');
  const statusCol = letter(COL['Status']);
  const rules = STATUSES.map(s => SpreadsheetApp.newConditionalFormatRule()
    .whenFormulaSatisfied(`=$${statusCol}2="${s}"`).setBackground(STATUS_COLORS[s])
    .setRanges([apps.getRange(2, 1, rows, HEADERS.length)]).build());
  rules.push(SpreadsheetApp.newConditionalFormatRule()   // overdue follow-ups in red text
    .whenFormulaSatisfied(`=AND($${letter(COL['Follow Up By'])}2<>"",$${letter(COL['Follow Up By'])}2<TODAY())`)
    .setFontColor('#c5221f').setRanges([apps.getRange(2, COL['Follow Up By'], rows, 1)]).build());
  apps.setConditionalFormatRules(rules);
  apps.setColumnWidths(1, HEADERS.length, 120);
  apps.setColumnWidth(COL['Role'], 260);
  apps.setColumnWidth(COL['Notes'], 300);

  const q = sheetNamed_(ss, QUEUE);
  q.getRange(1, 1, 1, QUEUE_HEADERS.length).setValues([QUEUE_HEADERS]).setFontWeight('bold')
    .setBackground('#202124').setFontColor('#ffffff');
  q.setFrozenRows(1);
  q.getRange('A2').setNote('This tab is rewritten by the agent. Reorder or remove jobs with the agent, not here.');

  buildDashboard_(ss);
  const s1 = ss.getSheetByName('Sheet1');
  if (s1 && ss.getSheets().length > 1 && s1.getLastRow() === 0) ss.deleteSheet(s1);
  ss.setActiveSheet(apps);
  return 'Tracker is set up. Now deploy it as a web app (see the instructions at the top).';
}

function buildDashboard_(ss) {
  const d = sheetNamed_(ss, DASH);
  d.clear();
  const sc = `${APPS}!F2:F`;   // Status column
  const rows = [['Job search dashboard', ''], ['', ''],
    ['Total applications', `=COUNTA(${APPS}!C2:C)`],
    ['Applied in the last 7 days', `=COUNTIF(${APPS}!B2:B,">="&TODAY()-7)`],
    ['Responses (anything past Applied)', `=B3-COUNTIF(${sc},"Applied")-COUNTIF(${sc},"No Response")`],
    ['Response rate', '=IF(B3=0,"",B5/B3)'],
    ['Follow-ups overdue', `=COUNTIFS(${APPS}!K2:K,"<"&TODAY(),${APPS}!K2:K,"<>")`],
    ['', ''], ['By status', 'Count']];
  STATUSES.forEach(s => rows.push([s, `=COUNTIF(${sc},"${s}")`]));
  d.getRange(1, 1, rows.length, 2).setValues(rows);
  d.getRange('A1').setFontSize(14).setFontWeight('bold');
  d.getRange('A9:B9').setFontWeight('bold');
  d.getRange('B6').setNumberFormat('0%');
  d.setColumnWidth(1, 260);
}

// ------------------------------------------------------------------ manual edits
function onEdit(e) {
  const sh = e.range.getSheet();
  if (sh.getName() !== APPS || e.range.getRow() < 2) return;
  const c = e.range.getColumn();
  if (c === COL['Status'] || c === COL['Interview Round'] || c === COL['Next Step']) {
    sh.getRange(e.range.getRow(), COL['Last Update']).setValue(today_());
    if (c === COL['Status'] && e.value && e.value !== 'Applied') {
      sh.getRange(e.range.getRow(), COL['Follow Up By']).clearContent();
    }
  }
}

// ------------------------------------------------------------------ web app
function doGet(e) {
  const params = Object.assign({}, (e && e.parameter) || {});
  if (!params.action) {
    // Visiting the /exec URL in a browser: make sure the tabs exist and confirm it works.
    ensureSetup_();
    return HtmlService.createHtmlOutput('<h2>Job tracker is ready.</h2><p>You can close this tab and go back to PowerShell.</p>');
  }
  return handle_(params);
}

function ensureSetup_() {
  if (!SpreadsheetApp.getActiveSpreadsheet().getSheetByName(APPS)) setup();
}

function doPost(e) {
  let body = {};
  try { body = JSON.parse(e.postData.contents || '{}'); } catch (err) { return json_({ok: false, error: 'bad json'}); }
  return handle_(body);
}

function handle_(req) {
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const props = PropertiesService.getScriptProperties();
    const saved = props.getProperty('TOKEN');
    if (req.action === 'claim') {
      if (!saved) props.setProperty('TOKEN', String(req.token || ''));
      else if (saved !== req.token) return json_({ok: false, error: 'This tracker is already connected to another token.'});
      return json_({ok: true, url: SpreadsheetApp.getActiveSpreadsheet().getUrl()});
    }
    if (!saved || req.token !== saved) return json_({ok: false, error: 'bad token'});
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    ensureSetup_();
    switch (req.action) {
      case 'ping': return json_({ok: true, url: ss.getUrl()});
      case 'list': return json_({ok: true, rows: listApps_(ss)});
      case 'upsert': return json_(Object.assign({ok: true}, upsert_(ss, req.row || {})));
      case 'update': return json_(Object.assign({ok: true}, update_(ss, req)));
      case 'queue': writeQueue_(ss, req.rows || []); return json_({ok: true});
      case 'inbox_scan': return json_(Object.assign({ok: true}, scanInbox_(ss, req.days)));
      case 'inbox_list': return json_({ok: true, rows: reviewRows_(ss)});
      case 'inbox_done': markReviewed_(ss, req.ids || [], req.note || 'done'); return json_({ok: true});
      case 'set_push':
        PropertiesService.getScriptProperties().setProperty('PUSH_TOPIC', String(req.topic || ''));
        pushAlert_('Resume agent', 'Phone alerts from the Sheet are on.', 'default');
        return json_({ok: true});
      case 'replies_list': return json_({ok: true, rows: replyRows_(ss)});
      case 'replies_done': markReplies_(ss, req.ids || [], req.note || 'drafted'); return json_({ok: true});
      case 'inbox_hourly': scheduleHourly_(); return json_({ok: true});
      case 'alerts_scan': return json_(Object.assign({ok: true}, scanAlerts_(ss, req.days)));
      case 'alerts_list': return json_({ok: true, rows: alertRows_(ss, !!req.all)});
      case 'alerts_done': markAlerts_(ss, req.urls || [], req.note || 'queued'); return json_({ok: true});
      default: return json_({ok: false, error: 'unknown action ' + req.action});
    }
  } catch (err) {
    return json_({ok: false, error: String(err)});
  } finally {
    lock.releaseLock();
  }
}

function listApps_(ss) {
  const sh = ss.getSheetByName(APPS);
  const n = sh.getLastRow() - 1;
  if (n < 1) return [];
  const vals = sh.getRange(2, 1, n, HEADERS.length).getValues();
  return vals.filter(r => r[COL['Company'] - 1] !== '').map(r => {
    const o = {};
    HEADERS.forEach((h, i) => { o[h] = r[i] instanceof Date ? Utilities.formatDate(r[i], ss.getSpreadsheetTimeZone(), 'yyyy-MM-dd') : r[i]; });
    return o;
  });
}

function findRow_(sh, id) {
  const n = sh.getLastRow() - 1;
  if (n < 1 || !id) return 0;
  const ids = sh.getRange(2, COL['Job ID'], n, 1).getValues();
  for (let i = 0; i < ids.length; i++) if (String(ids[i][0]) === String(id)) return i + 2;
  return 0;
}

function upsert_(ss, row) {
  const sh = ss.getSheetByName(APPS);
  let r = findRow_(sh, row['Job ID']);
  const created = !r;
  if (!r) {
    r = sh.getLastRow() + 1;
    sh.getRange(r, COL['Job ID']).setValue(row['Job ID'] || '');
    sh.getRange(r, COL['Status']).setValue(row['Status'] || 'Applied');
    sh.getRange(r, COL['Last Update']).setValue(today_());
    const followUp = row['Date Applied'] ? asDate_(row['Date Applied']) : today_();
    followUp.setDate(followUp.getDate() + 7);
    if ((row['Status'] || 'Applied') === 'Applied') sh.getRange(r, COL['Follow Up By']).setValue(followUp);
    sh.getRange(r, COL['Days Since Update']).setFormula(`=IF(H${r}="","",TODAY()-H${r})`);
    if (row['Notes']) sh.getRange(r, COL['Notes']).setValue(row['Notes']);
  }
  AGENT_FIELDS.forEach(h => {
    if (row[h] === undefined || row[h] === '') return;
    let v = row[h];
    if (h === 'Date Applied') v = asDate_(v);
    sh.getRange(r, COL[h]).setValue(v);
  });
  return {row: r, created: created};
}

// Which of rows ({id, company}) a change for company is about: whole names only ("Block" is not "Blockchain.com").
// With an id that wasn't found, only a row without a Job ID (typed into the sheet by hand) can be meant.
function sameName_(rows, id, company) {
  const key = key_(company), found = [];
  rows.forEach((row, i) => { if (key && key_(row.company) === key && !(id && row.id)) found.push(i); });
  return found;
}

function update_(ss, req) {
  const sh = ss.getSheetByName(APPS);
  let r = findRow_(sh, req.id);
  if (!r && req.company) {
    const n = sh.getLastRow() - 1;
    const rows = (n > 0 ? sh.getRange(2, 1, n, HEADERS.length).getValues() : []).map(v =>
      ({id: String(v[COL['Job ID'] - 1] || ''), company: v[COL['Company'] - 1], role: v[COL['Role'] - 1]}));
    const found = sameName_(rows, req.id, req.company);
    if (found.length > 1) {
      return {ok: false, error: 'Several applications match ' + req.company + ', so nothing was changed: ' +
        found.map(i => `${rows[i].company} | ${rows[i].role} | ${rows[i].id || 'no Job ID, row ' + (i + 2)}`).join('; ')};
    }
    if (found.length) r = found[0] + 2;
  }
  if (!r) return {ok: false, error: 'No matching application found'};
  const set = (h, v) => { if (v !== undefined && v !== null && v !== '') sh.getRange(r, COL[h]).setValue(v); };
  if (req.status) {
    if (STATUSES.indexOf(req.status) < 0) return {ok: false, error: 'Status must be one of: ' + STATUSES.join(', ')};
    set('Status', req.status);
    if (req.status !== 'Applied') sh.getRange(r, COL['Follow Up By']).clearContent();
  }
  set('Interview Round', req.round);
  set('Next Step', req.next_step);
  if (req.next_date) set('Next Step Date', asDate_(req.next_date));
  if (req.note) {
    const cur = sh.getRange(r, COL['Notes']).getValue();
    set('Notes', (cur ? cur + '\n' : '') + Utilities.formatDate(new Date(), ss.getSpreadsheetTimeZone(), 'MM/dd') + ': ' + req.note);
  }
  set('Last Update', today_());
  return {row: r, company: sh.getRange(r, COL['Company']).getValue(), role: sh.getRange(r, COL['Role']).getValue()};
}

function writeQueue_(ss, rows) {
  const q = ss.getSheetByName(QUEUE) || sheetNamed_(ss, QUEUE);
  const last = q.getLastRow();
  if (last > 1) q.getRange(2, 1, last - 1, QUEUE_HEADERS.length).clearContent();
  if (!rows.length) return;
  const vals = rows.map((r, i) => [i + 1, r.company || '', r.role || '', r.location || '', r.base || '',
    r.posted || '', r.flags || '', r.reason || '', r.url || '']);
  q.getRange(2, 1, vals.length, QUEUE_HEADERS.length).setValues(vals);
}

// ------------------------------------------------------------------ inbox tracking (Gmail, read-only)
const REVIEW = 'Inbox Review';
const REVIEW_HEADERS = ['Message ID', 'Date', 'From', 'Subject', 'Snippet', 'Guessed Company', 'Guess', 'Resolved'];
const RANK = {'Applied': 0, 'No Response': 0, 'Online Assessment': 1, 'Recruiter Screen': 2, 'Technical Interview': 3,
  'Final Round': 4, 'Offer': 5, 'Accepted': 6, 'Rejected': 9, 'Withdrawn': 9};
const RULES = [   // first match wins; tested on subject + body, lowercased
  ['Offer', /\b(offer letter|offer of employment|pleased to (offer|extend)|extend(ing)? (you )?an offer)\b/],
  ['Rejected', /unfortunately|not (be )?moving forward|decided (not )?to (move|pursue|proceed)[^.]{0,40}(other|different) candidates|other candidates|not been selected|not selected|will not be (proceeding|moving)|position has been filled|no longer (under consideration|considering)|regret to inform/],
  ['Online Assessment', /hackerrank|codesignal|codility|karat|hirevue|online assessment|coding (assessment|challenge)|take[- ]home|technical assessment|\bassessment invitation/],
  ['Final Round', /final round|virtual onsite|on-?site interview|superday|final interview/],
  ['Technical Interview', /technical (interview|screen)|coding interview|interview loop|pair programming interview/],
  ['Recruiter Screen', /phone screen|recruiter (call|screen|chat)|introductory call|intro call|calendly\.com|goodtime\.io|share your availability|invited? you to (a |an )?(interview|call|chat|conversation)|interview (invitation|request)|schedule (an |a |your )?(interview|call|chat|phone|time)/],
];
// The Rejected words that leave no doubt (the ones above without a bare "unfortunately", and "will not move forward"),
// unless the same sentence puts one of the UNSURE words before them.
const DEFINITE = /not (be )?moving forward|decided (not )?to (move|pursue|proceed)[^.]{0,40}(other|different) candidates|other candidates|not been selected|not selected|will not be (proceeding|moving)|position has been filled|no longer (under consideration|considering)|regret to inform|(\bnot|n['\u2019]t|\bcannot|\bunable to) ((be|to) )?(mov(e|ing)|proceed(ing)?|advanc(e|ing)|continu(e|ing))\b/;
const UNSURE = /\b(if|should you|in case|whether)\b/;
const CONFIRM = /(thank you|thanks) for (applying|your application|your interest|submitting)|application (has been )?(received|submitted)|we('ve| have) received your application/;

function setupInbox() {
  scheduleHourly_();
  const r = scanInbox_(SpreadsheetApp.getActiveSpreadsheet(), 14);
  Logger.log(JSON.stringify(r));
  return r;
}

// Hourly: recruiter emails get answered fast (replying within a day matters), and job alerts stay fresh.
function scheduleHourly_() {
  ScriptApp.getProjectTriggers().filter(t => t.getHandlerFunction() === 'scanInboxDaily')
    .forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('scanInboxDaily').timeBased().everyHours(1).create();
  PropertiesService.getScriptProperties().setProperty('SCHEDULE', 'hourly');
}

// ------------------------------------------------------------------ phone alerts and the Replies tab
// An email that needs Ryan's answer (interview request, online assessment, recruiter question, offer) goes in the
// 'Replies' tab and sends a phone alert through ntfy (only the company, stage, and subject). The PC drafts a reply;
// Ryan sends it himself. Nothing is sent from Gmail.
const REPLIES = 'Replies';
const REPLY_HEADERS = ['Message ID', 'Date', 'Company', 'Stage', 'From', 'Subject', 'Body', 'Status'];
const NEEDS_REPLY = /Online Assessment|Recruiter Screen|Technical|Final|Offer/;

function repliesSheet_(ss) {
  let sh = ss.getSheetByName(REPLIES);
  if (!sh) {
    sh = ss.insertSheet(REPLIES);
    sh.getRange(1, 1, 1, REPLY_HEADERS.length).setValues([REPLY_HEADERS]).setFontWeight('bold')
      .setBackground('#202124').setFontColor('#ffffff');
    sh.setFrozenRows(1);
    sh.hideColumns(1);
  }
  return sh;
}

function needsReply_(ss, id, date, company, stage, from, subj, body) {
  const sh = repliesSheet_(ss);
  const n = sh.getLastRow() - 1;
  if (n > 0 && sh.getRange(2, 1, n, 1).getValues().some(r => String(r[0]) === id)) return;
  sh.appendRow([id, date, company, stage, from, subj, String(body || '').slice(0, 3000), '']);
  pushAlert_(`${company}: ${stage}`, subj, 'high');
}

function pushAlert_(title, message, priority) {
  const topic = PropertiesService.getScriptProperties().getProperty('PUSH_TOPIC');
  if (!topic) return;
  try {
    UrlFetchApp.fetch('https://ntfy.sh/' + topic, {method: 'post', payload: String(message || '').slice(0, 300),
      headers: {Title: String(title).replace(/[^\x20-\x7E]/g, '').slice(0, 100), Priority: priority || 'default',
                Tags: 'briefcase'}, muteHttpExceptions: true});
  } catch (e) { Logger.log('push: ' + e); }
}

function replyRows_(ss) {
  const sh = repliesSheet_(ss);
  const n = sh.getLastRow() - 1;
  if (n < 1) return [];
  return sh.getRange(2, 1, n, REPLY_HEADERS.length).getValues()
    .map(r => Object.fromEntries(REPLY_HEADERS.map((h, i) => [h, r[i] instanceof Date ? Utilities.formatDate(r[i], ss.getSpreadsheetTimeZone(), 'yyyy-MM-dd') : r[i]])))
    .filter(r => !r['Status']);
}

function markReplies_(ss, ids, note) {
  const sh = repliesSheet_(ss);
  const n = sh.getLastRow() - 1;
  if (n < 1) return;
  const want = new Set(ids.map(String));
  sh.getRange(2, 1, n, 1).getValues().forEach((r, i) => {
    if (want.has(String(r[0]))) sh.getRange(i + 2, REPLY_HEADERS.length).setValue(note);
  });
}

function scanInboxDaily() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  if (PropertiesService.getScriptProperties().getProperty('SCHEDULE') !== 'hourly') {
    try { scheduleHourly_(); } catch (e) { Logger.log('schedule: ' + e); }
  }
  // The web app holds this lock during a request, so the hourly check and `checkinbox` never read the inbox at once.
  const lock = LockService.getScriptLock();
  if (lock.tryLock(30000)) {
    try { scanInbox_(ss); } finally { lock.releaseLock(); }
  } else {
    Logger.log('inbox: another check or a request from the PC is running; the next hour reads the inbox');
  }
  try { scanAlerts_(ss); } catch (e) { Logger.log('alerts: ' + e); }
}

const NO_OFFER = /\b(unable to|not able to|cannot|can not|can['\u2019]t|won['\u2019]t)\b/;

// Is phrase in a sentence that doesn't say one of the unless words before it?
function said_(text, phrase, unless) {
  return text.split(/(?<=[.!?])\s+/).some(s => { const m = s.match(phrase); return !!m && !unless.test(s.slice(0, m.index)); });
}

// An offer phrase counts unless its own sentence says before it that there can't be one.
function offered_(text, phrase) { return said_(text, phrase, NO_OFFER); }

// What one email (subject + body, lowercased) says, without any Google call so the tests can run it: the status it
// points to ('' for none) and what to do with it. 'apply' still needs one clear application (see scanInbox_).
function classify_(text) {
  const matches = r => r[0] === 'Offer' ? offered_(text, r[1]) : r[1].test(text);
  const first = RULES.findIndex(matches);
  let status = first < 0 ? '' : RULES[first][0];
  // "Unfortunately we need to reschedule your interview" and "if you are not selected" are not rejections. When the
  // email also reads like a later rule, Ryan looks at it: a false alert costs less than a hidden interview.
  if (status === 'Rejected' && !said_(text, DEFINITE, UNSURE)) {
    const later = RULES.slice(first + 1).find(matches);
    if (later) return {status: later[0], action: 'review'};
  }
  const confirm = CONFIRM.test(text);
  // A "we got your application" mail that also matches a rule is not clear enough to act on.
  return {status: status, action: confirm ? (status ? 'review' : 'ignore') : (status ? 'apply' : 'review')};
}

function key_(s) {
  return String(s || '').toLowerCase().replace(/\(.*?\)/g, '')
    .replace(/\b(the|inc|llc|corp|corporation|co|ltd|technologies|technology|labs|systems|group|holdings)\b\.?/g, '')
    .replace(/[^a-z0-9]/g, '');
}

// Additions a company's mail domain often has (the same lists as resume_tools/outreach.py).
const NAME_STARTS = ['get', 'with', 'join', 'try', 'use', 'go'];
const NAME_ENDINGS = ['ai', 'hq', 'inc', 'app', 'labs', 'tech', 'corp', 'group', 'io'];

// Is the company with this key_ named by the sender or the subject? Whole words and whole domain labels only, so
// "Intel" is not in "Intelligence" and Box is not dropbox.com.
function namedIn_(key, from, subject) {
  const sender = String(from || '');
  const parts = sender.match(/^(.*?)<([^<>]*)>[^<>]*$/) || (sender.indexOf('@') < 0 ? ['', sender, ''] : ['', '', sender]);
  const at = parts[2].lastIndexOf('@');
  const local = at < 0 ? '' : parts[2].slice(0, at), domain = at < 0 ? '' : parts[2].slice(at + 1);
  const inWords = text => {
    // The hyphen of "T-Mobile" is inside a word: split there, "at T-Mobile" would name AT&T.
    const words = String(text || '').toLowerCase().replace(/\b([a-z0-9])-(?=[a-z0-9])/g, '$1')
      .split(/[^a-z0-9]+/).filter(w => w);
    return words.some((w, i) => {
      for (let j = i + 1; j <= words.length; j++) {
        const run = key_(words.slice(i, j).join(' '));   // "door dash" is DoorDash, "the trade desk" The Trade Desk
        if (run === key) return true;
        if (run.length > key.length) return false;
      }
      return false;
    });
  };
  if ([subject, parts[1], local].some(inWords)) return true;
  const names = [key].concat(NAME_STARTS.map(s => s + key), NAME_ENDINGS.map(e => key + e));
  const labels = domain.toLowerCase().split('.').map(label => label.replace(/[^a-z0-9]/g, ''));
  // The last two together are a company named after its domain ("Blockchain.com").
  return labels.slice(0, -1).some(label => names.indexOf(label) >= 0) || labels.slice(-2).join('') === key;
}

function bodyText_(payload) {
  let out = '';
  const walk = p => {
    if (!p) return;
    if (p.body && p.body.data && /^text\/(plain|html)/.test(p.mimeType || '')) {
      let t = decode_(p.body.data);
      if (!t) return;
      if (/html/.test(p.mimeType)) t = t.replace(/<style[\s\S]*?<\/style>/gi, ' ').replace(/<[^>]+>/g, ' ').replace(/&nbsp;/g, ' ');
      if (!out || /plain/.test(p.mimeType)) out = t;
    }
    (p.parts || []).forEach(walk);
  };
  walk(payload);
  return out.replace(/\s+/g, ' ').slice(0, 6000);
}

function decode_(data) {
  // The Gmail advanced service usually hands back body data already decoded, as a byte array; older responses
  // can be a web-safe base64 string (sometimes without padding). Anything undecodable is skipped, not fatal.
  try {
    if (Array.isArray(data)) return Utilities.newBlob(data).getDataAsString();
    let s = String(data).replace(/-/g, '+').replace(/_/g, '/');
    while (s.length % 4) s += '=';
    return Utilities.newBlob(Utilities.base64Decode(s)).getDataAsString();
  } catch (e) {
    return '';
  }
}

const QUOTA = /quota|rate limit|429/i;

// One Gmail call, tried again after a short wait when it hits the quota.
function withRetry_(fn) {
  for (let i = 0; i < 3; i++) {
    try { return fn(); } catch (e) {
      if (!QUOTA.test(String(e)) || i === 2) throw e;
      Utilities.sleep(20000 * (i + 1));   // Gmail's per-minute quota resets quickly
    }
  }
}

// INBOX_LAST or ALERTS_LAST after a check that began reading at windowStart and has handled everything up to reached
// (all in seconds). The minute of overlap catches emails that arrive out of order. It never moves back, and a check
// that began after the old value leaves it alone: the emails in between are still unread.
function nextCursor_(old, windowStart, reached) {
  return old && windowStart > old ? old : Math.max(old, reached - 60);
}

// The message ids in INBOX_DONE, oldest first. A missing or damaged value counts as empty.
function doneIds_(raw) {
  try {
    const ids = JSON.parse(raw || '[]');
    return Array.isArray(ids) ? ids.map(String) : [];
  } catch (e) { return []; }
}

// Reads the emails since the last check, oldest first, so statuses change in the order things happened. A check that
// stops (150 emails, or Gmail's quota) goes on from there next time. With days it reads that whole window again.
// The caller holds the script lock.
function scanInbox_(ss, days) {
  ensureSetup_();
  const props = PropertiesService.getScriptProperties();
  const start = Math.floor(Date.now() / 1000);
  const last = Number(props.getProperty('INBOX_LAST') || 0);
  const after = days ? start - days * 86400 : (last || start - 14 * 86400);
  const apps = listApps_(ss).filter(a => a['Company']);
  const keys = apps.map(a => ({k: key_(a['Company']), a: a})).filter(x => x.k.length >= 2)
    .sort((x, y) => y.k.length - x.k.length);
  const done = new Set(doneIds_(props.getProperty('INBOX_DONE')));
  const seen = new Set(reviewRows_(ss, true).map(r => String(r['Message ID'])));
  if (!days) done.forEach(id => seen.add(id));
  let pageToken, n = 0, updated = [], review = 0, stopped = '';
  let tried = 0, reached = 0, unsaved = 0;
  const handled = id => { seen.add(id); done.delete(id); done.add(id); unsaved++; };
  const save = () => {
    // 400 ids stay under the 9 KB limit of one property. They go first: a cut-off between the two loses nothing.
    props.setProperty('INBOX_DONE', JSON.stringify([...done].slice(-400)));
    const next = nextCursor_(last, after, reached);
    if (next > last) props.setProperty('INBOX_LAST', String(next));
    unsaved = 0;
  };
  // Only emails that look like recruiting mail (the same words as the forwarding filter), so the check reads a
  // handful of emails a day instead of the whole inbox and stays far below Gmail's per-minute quota.
  const q = `after:${after} -from:me -category:promotions -category:social ` +
    '{application applying applied interview assessment offer unfortunately "next steps" recruiter recruiting ' +
    'hackerrank codesignal candidacy "moving forward" "your candidacy" position}';
  // Gmail lists newest first, so every id is listed before the first email is read. A list that breaks off is
  // missing the oldest emails: nothing is read then, and the next check starts over from the same place.
  let messages = [];
  do {
    let res;
    try { res = withRetry_(() => Gmail.Users.Messages.list('me', {q: q, maxResults: 500, pageToken: pageToken})); }
    catch (e) { stopped = String(e).slice(0, 200); messages = []; break; }
    messages.push(...(res.messages || []));
    pageToken = res.nextPageToken;
  } while (pageToken);
  for (const m of messages.reverse()) {
    if (seen.has(m.id)) continue;
    if (tried >= 150) { stopped = 'read 150 emails; the rest are read on the next check'; break; }
    if (unsaved >= 25) save();   // Google cuts a long check off without warning
    let msg;
    try { msg = withRetry_(() => Gmail.Users.Messages.get('me', m.id, {format: 'full'})); }
    catch (e) {
      if (QUOTA.test(String(e))) { stopped = String(e).slice(0, 200); break; }
      tried++;
      handled(m.id);
      if (!/\b404\b|not found/i.test(String(e))) {   // a deleted email needs no look
        addReview_(ss, [m.id, '', '', '(this email could not be read)', '', '', '', '']);
        review++;
      }
      continue;
    }
    Utilities.sleep(150);
    tried++;
    n++;
    handled(m.id);
    reached = Math.floor(Number(msg.internalDate) / 1000);
    const h = {};
    (msg.payload.headers || []).forEach(x => { h[x.name.toLowerCase()] = x.value; });
    const subj = h['subject'] || '', from = h['from'] || '';
    let body = '';
    try { body = bodyText_(msg.payload); } catch (e) { body = msg.snippet || ''; }
    const text = (subj + ' ' + (body || msg.snippet || '')).toLowerCase();
    const strong = keys.filter(x => namedIn_(x.k, from, subj));   // company in the sender or subject
    const words = ' ' + text.slice(0, 3000).replace(/[^a-z0-9]+/g, ' ') + ' ';
    const weak = keys.filter(x => {
      const name = ' ' + String(x.a['Company']).toLowerCase().replace(/\(.*?\)/g, '').replace(/[^a-z0-9]+/g, ' ').trim() + ' ';
      return name.trim().length >= 3 && words.indexOf(name) >= 0;
    });
    const hits = strong.length ? strong : weak;
    if (!hits.length) continue;  // not about an application
    const companies = [...new Set(hits.map(x => x.a['Company']))];
    const found = classify_(text), status = found.status;
    const date = new Date(Number(msg.internalDate));
    const dstr = Utilities.formatDate(date, ss.getSpreadsheetTimeZone(), 'MM/dd');
    if (found.action === 'ignore') continue;  // plain "we got your application"
    if (!status && !strong.length) continue;  // a passing mention of a company name
    const target = companies.length === 1 ? apps.filter(a => a['Company'] === companies[0]) : [];
    if (found.action === 'apply' && target.length === 1 && strong.length > 0) {
      const a = target[0], cur = a['Status'] || 'Applied', next = status;
      let refused = false;
      if (next !== cur && (next === 'Rejected' || (RANK[next] || 0) > (RANK[cur] || 0))) {
        refused = update_(ss, {id: a['Job ID'], company: a['Company'], status: next,
                               note: `${dstr} email: ${subj.slice(0, 80)}`}).ok === false;
        if (!refused) {
          a['Status'] = next;   // the next email in this check compares with it
          updated.push(`${a['Company']}: ${cur} -> ${next}`);
        }
      }
      if (!refused) {  // a refused update is left for review below
        if (NEEDS_REPLY.test(next) && Number(msg.internalDate) > Date.now() - 7 * 86400000) {
          needsReply_(ss, m.id, Utilities.formatDate(date, ss.getSpreadsheetTimeZone(), 'yyyy-MM-dd'), a['Company'],
                      next, from, subj, body || msg.snippet);
        }
        continue;
      }
    }
    if (status && NEEDS_REPLY.test(status) && strong.length && Number(msg.internalDate) > Date.now() - 7 * 86400000) {
      needsReply_(ss, m.id, Utilities.formatDate(date, ss.getSpreadsheetTimeZone(), 'yyyy-MM-dd'),
                  companies.join(' / '), status, from, subj, body || msg.snippet);
    }
    addReview_(ss, [m.id, Utilities.formatDate(date, ss.getSpreadsheetTimeZone(), 'yyyy-MM-dd'), from, subj,
      text.slice(0, 400), companies.join(' / '), status, '']);
    review++;
  }
  if (!stopped) reached = start;   // not the end: an email that arrived meanwhile is for the next check
  save();
  return {account: Session.getEffectiveUser().getEmail(), scanned: n, updated: updated, review: review,
          stopped: stopped};
}

function reviewSheet_(ss) {
  let sh = ss.getSheetByName(REVIEW);
  if (!sh) {
    sh = ss.insertSheet(REVIEW);
    sh.getRange(1, 1, 1, REVIEW_HEADERS.length).setValues([REVIEW_HEADERS]).setFontWeight('bold')
      .setBackground('#202124').setFontColor('#ffffff');
    sh.setFrozenRows(1);
    sh.hideColumns(1);
  }
  return sh;
}

function addReview_(ss, row) { reviewSheet_(ss).appendRow(row); }

function reviewRows_(ss, all) {
  const sh = reviewSheet_(ss);
  const n = sh.getLastRow() - 1;
  if (n < 1) return [];
  return sh.getRange(2, 1, n, REVIEW_HEADERS.length).getValues()
    .map(r => Object.fromEntries(REVIEW_HEADERS.map((h, i) => [h, r[i] instanceof Date ? Utilities.formatDate(r[i], ss.getSpreadsheetTimeZone(), 'yyyy-MM-dd') : r[i]])))
    .filter(r => all || !r['Resolved']);
}

function markReviewed_(ss, ids, note) {
  const sh = reviewSheet_(ss);
  const n = sh.getLastRow() - 1;
  if (n < 1) return;
  const col = sh.getRange(2, 1, n, 1).getValues();
  col.forEach((r, i) => { if (ids.indexOf(String(r[0])) >= 0) sh.getRange(i + 2, REVIEW_HEADERS.length).setValue(note); });
}

// ------------------------------------------------------------------ job-alert emails (read-only)
// LinkedIn / Handshake / Berkeley list / other job-alert emails carry links to postings. The daily check copies each
// job link (title, company, location, link) into the 'Job Alerts' tab; the PC's night job turns the good ones into
// queued jobs (no Claude) and marks them used. Nothing is sent, labeled, or changed in Gmail.
const ALERTS = 'Job Alerts';
const ALERT_HEADERS = ['Message ID', 'Date', 'Source', 'Title', 'Company', 'Location', 'URL', 'Context', 'Used'];
const ALERT_QUERY = '(label:job-alerts OR from:(jobalerts-noreply@linkedin.com OR jobs-noreply@linkedin.com OR ' +
  'joinhandshake.com OR handshake OR untapped.io OR ripplematch.com OR simplify.jobs OR wellfound.com OR builtin.com ' +
  'OR hiring.cafe OR welcometothejungle.com OR otta.com) OR (from:berkeley.edu subject:(job OR jobs OR hiring OR ' +
  '"new grad" OR "full-time" OR recruiting)))';
const ALERT_TITLE = /engineer|developer|scientist|analyst|\bswe\b|software|\bdata\b|machine learning|\bml\b|\bai\b|backend|back end|platform|infrastructure|full[- ]?stack/i;
const ALERT_SKIP = /unsubscribe|view all|see all|manage|settings|privacy|help|premium|search for|similar jobs|apply now$|^view job$|^apply$/i;

function alertSheet_(ss) {
  let sh = ss.getSheetByName(ALERTS);
  if (!sh) {
    sh = ss.insertSheet(ALERTS);
    sh.getRange(1, 1, 1, ALERT_HEADERS.length).setValues([ALERT_HEADERS]).setFontWeight('bold')
      .setBackground('#202124').setFontColor('#ffffff');
    sh.setFrozenRows(1);
    sh.hideColumns(1);
  }
  return sh;
}

function htmlBody_(payload) {
  let html = '';
  const walk = p => {
    if (!p) return;
    if (p.body && p.body.data && /^text\/html/.test(p.mimeType || '') && !html) html = decode_(p.body.data) || '';
    (p.parts || []).forEach(walk);
  };
  walk(payload);
  return html;
}

function plain_(h) {
  return String(h || '').replace(/<(br|\/p|\/div|\/td|\/tr|\/li|\/h\d)[^>]*>/gi, ' | ').replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;|&#160;/g, ' ').replace(/&amp;/g, '&').replace(/&#39;|&apos;/g, "'").replace(/&quot;/g, '"')
    .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/\s+/g, ' ').trim();
}

function normJobUrl_(u) {
  u = String(u || '').replace(/&amp;/g, '&');
  const li = u.match(/linkedin\.com\/(?:comm\/)?jobs\/view\/(\d+)/);
  if (li) return 'https://www.linkedin.com/jobs/view/' + li[1] + '/';
  return u.split('#')[0];
}

function jobLinks_(html) {
  const out = [], seen = new Set();
  const re = /<a\b[^>]*href=["']([^"']+)["'][^>]*>([\s\S]*?)<\/a>/gi;
  let m;
  while ((m = re.exec(html))) {
    const url = normJobUrl_(m[1]);
    const title = plain_(m[2]).replace(/^\|+|\|+$/g, '').trim();
    if (!/^https?:/.test(url) || title.length < 6 || title.length > 120) continue;
    if (!ALERT_TITLE.test(title) || ALERT_SKIP.test(title)) continue;
    if (seen.has(url)) continue;
    seen.add(url);
    let tail = html.slice(re.lastIndex, re.lastIndex + 1500);
    const nextA = tail.search(/<a\b/i);
    if (nextA >= 0) tail = tail.slice(0, nextA);   // stop at the next link (often the next job)
    const after = plain_(tail).slice(0, 300);
    out.push({url: url, title: title, context: after});
  }
  return out;
}

function guessCompanyLoc_(context, title) {
  const segs = String(context || '').split(/[|·•]/).map(x => x.trim())
    .filter(x => x && x !== title && !ALERT_SKIP.test(x));
  const isLoc = x => /,\s*[A-Z]{2}\b|remote|united states|california|bay area|hybrid|on-?site/i.test(x);
  let company = '', loc = '';
  for (const x of segs.slice(0, 4)) {
    if (!loc && isLoc(x)) { loc = x.slice(0, 80); continue; }
    if (!company && !isLoc(x) && x.length <= 60 && !/\d{2,}|ago|apply|alumni|connection|salary|\$/i.test(x)) company = x;
  }
  return [company, loc];
}

function scanAlerts_(ss, days) {
  const props = PropertiesService.getScriptProperties();
  const start = Math.floor(Date.now() / 1000);
  const last = Number(props.getProperty('ALERTS_LAST') || 0);
  const after = days ? start - days * 86400 : (last || start - 7 * 86400);
  const sh = alertSheet_(ss);
  const n0 = sh.getLastRow() - 1;
  const have = new Set(n0 > 0 ? sh.getRange(2, 7, n0, 1).getValues().map(r => String(r[0])) : []);
  const doneMsgs = new Set(n0 > 0 ? sh.getRange(2, 1, n0, 1).getValues().map(r => String(r[0])) : []);
  let pageToken, read = 0, added = 0, stopped = '', unread = false;
  do {
    let res;
    try {
      res = withRetry_(() => Gmail.Users.Messages.list('me', {q: `after:${after} ${ALERT_QUERY}`, maxResults: 50, pageToken: pageToken}));
    }
    catch (e) { stopped = String(e).slice(0, 200); break; }
    pageToken = res.nextPageToken;
    for (const m of (res.messages || [])) {
      if (doneMsgs.has(m.id)) continue;
      if (read >= 60) { stopped = 'read 60 alert emails; the rest are read on the next check'; break; }
      let msg;
      try { msg = withRetry_(() => Gmail.Users.Messages.get('me', m.id, {format: 'full'})); }
      catch (e) {
        if (QUOTA.test(String(e))) { stopped = String(e).slice(0, 200); break; }
        if (!/\b404\b|not found/i.test(String(e))) unread = true;   // a deleted email needs no second try
        continue;
      }
      Utilities.sleep(150);
      read++;
      const h = {};
      (msg.payload.headers || []).forEach(x => { h[x.name.toLowerCase()] = x.value; });
      const from = String(h['from'] || '');
      const source = /linkedin/i.test(from) ? 'LinkedIn' : /handshake/i.test(from) ? 'Handshake' :
        /berkeley\.edu/i.test(from) ? 'Berkeley' : from.replace(/<.*>/, '').trim().slice(0, 40);
      const date = Utilities.formatDate(new Date(Number(msg.internalDate)), ss.getSpreadsheetTimeZone(), 'yyyy-MM-dd');
      let html = '';
      try { html = htmlBody_(msg.payload); } catch (e) { html = ''; }
      const rows = [];
      jobLinks_(html).forEach(j => {
        if (have.has(j.url)) return;
        have.add(j.url);
        const cl = guessCompanyLoc_(j.context, j.title);
        rows.push([m.id, date, source, j.title, cl[0], cl[1], j.url, j.context.slice(0, 300), '']);
      });
      if (!rows.length) rows.push([m.id, date, source, '(no job links found)', '', '', '', '', 'empty']);
      sh.getRange(sh.getLastRow() + 1, 1, rows.length, ALERT_HEADERS.length).setValues(rows);
      added += rows.filter(r => r[8] !== 'empty').length;
    }
    if (stopped) break;
  } while (pageToken);
  // An email that couldn't be read holds ALERTS_LAST back, for at most the 7 days a first check looks at. An alert
  // that arrived during this check is for the next one.
  if (!stopped) props.setProperty('ALERTS_LAST', String(nextCursor_(last, after, unread ? start - 7 * 86400 : start)));
  return {alerts_read: read, jobs_found: added, stopped: stopped};
}

function alertRows_(ss, all) {
  const sh = alertSheet_(ss);
  const n = sh.getLastRow() - 1;
  if (n < 1) return [];
  return sh.getRange(2, 1, n, ALERT_HEADERS.length).getValues()
    .map(r => Object.fromEntries(ALERT_HEADERS.map((h, i) => [h, r[i] instanceof Date ? Utilities.formatDate(r[i], ss.getSpreadsheetTimeZone(), 'yyyy-MM-dd') : r[i]])))
    .filter(r => r['URL'] && (all || !r['Used']));
}

function markAlerts_(ss, urls, note) {
  const sh = alertSheet_(ss);
  const n = sh.getLastRow() - 1;
  if (n < 1 || !urls.length) return;
  const want = new Set(urls.map(String));
  const col = sh.getRange(2, 7, n, 1).getValues();
  col.forEach((r, i) => { if (want.has(String(r[0]))) sh.getRange(i + 2, ALERT_HEADERS.length).setValue(note); });
}

// ------------------------------------------------------------------ helpers
function sheetNamed_(ss, name) { return ss.getSheetByName(name) || ss.insertSheet(name); }
function json_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }
function today_() { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), d.getDate()); }
function asDate_(s) {
  if (s instanceof Date) return s;
  const m = String(s).match(/^(\d{4})-(\d{2})-(\d{2})/);
  return m ? new Date(+m[1], +m[2] - 1, +m[3]) : today_();
}
