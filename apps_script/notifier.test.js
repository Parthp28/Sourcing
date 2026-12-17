// Tests for apps_script/Code.js with mocked Google services.  Run: node --test apps_script/notifier.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const HEADER = ['Company', 'Role', 'Location', 'Work Type', 'Posted', 'Discovered', 'Apply Link', 'Job Key',
  'Status', 'Applied Date', 'Notes', 'Resume', 'Classification', 'Classification Reason', 'Role Category',
  'Level / Experience', 'Employment Type', 'Discovery', 'Availability', 'Last Seen'];

function row(o) {
  const r = HEADER.map(() => '');
  const set = (name, v) => { r[HEADER.indexOf(name)] = v; };
  set('Company', o.company || 'Acme'); set('Role', o.title || 'Software Engineer');
  set('Location', o.location || 'Austin, TX'); set('Discovered', o.discovered || '2030-03-10 09:17:00 PDT');
  set('Apply Link', o.link === undefined ? `=HYPERLINK("https://jobs.example/${o.key}", "Apply")` : o.link);
  set('Job Key', o.key); set('Classification', o.priority || 'HIGH');
  set('Employment Type', o.employment || 'Full-time'); set('Discovery', o.discovery === undefined ? 'New' : o.discovery);
  set('Status', o.status || '');
  return r;
}

function load(rows, opts = {}) {
  const grid = [HEADER, ...rows];
  const sent = [];
  const props = Object.assign({}, opts.props || {});
  let mailFails = opts.mailFails || 0;
  const writes = [];
  const sheet = {
    getParent: () => ({ getSpreadsheetTimeZone: () => 'America/Los_Angeles' }),
    getDataRange: () => ({ getDisplayValues: () => grid.map(r => r.map(v => (String(v).startsWith('=HYPERLINK') ? 'Apply' : v))) }),
    getRange: (r, c, n) => ({
      getFormulas: () => grid.slice(r - 1, r - 1 + n).map(x => [String(x[c - 1]).startsWith('=') ? x[c - 1] : '']),
      getRichTextValues: () => grid.slice(r - 1, r - 1 + n).map(x => [{ getLinkUrl: () => (opts.rich && opts.rich[x[7]]) || null }]),
      getValues: () => grid.slice(r - 1, r - 1 + n).map(x => [x[c - 1]]),
      setValue: () => writes.push('cell'), setValues: () => writes.push('cells'),
    }),
  };
  const ctx = {
    console: { log: () => {} },
    SpreadsheetApp: { getActive: () => ({ getSheets: () => [sheet], getUrl: () => 'https://docs.google.com/spreadsheets/d/TEST' }) },
    PropertiesService: { getScriptProperties: () => ({
      getProperties: () => Object.assign({}, props),
      setProperties: (o) => Object.assign(props, o),
      deleteProperty: (k) => { delete props[k]; },
    }) },
    MailApp: { sendEmail: (m) => { if (mailFails > 0) { mailFails--; throw new Error('Service unavailable'); } sent.push(m); } },
    Session: { getEffectiveUser: () => ({ getEmail: () => 'owner@example.com' }) },
    LockService: { getScriptLock: () => ({ tryLock: () => !opts.locked, releaseLock: () => {} }) },
    Utilities: { formatDate: (d, tz, fmt) => d.toLocaleString('sv-SE', { timeZone: tz }).replace('T', ' ') },
    Date,
  };
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'Code.js'), 'utf8'), ctx);
  return { ctx, sent, props, writes, grid };
}

const NOW = new Date(Date.UTC(2030, 2, 10, 18, 0, 0));   // 2030-03-10 11:00 PDT

test('policy: only New HIGH/MEDIUM, HIGH first; REVIEW, Baseline and historical rows are never emailed', () => {
  const { ctx, sent, props } = load([
    row({ key: 'm1', priority: 'MEDIUM' }), row({ key: 'h1', priority: 'HIGH' }),
    row({ key: 'r1', priority: 'REVIEW' }), row({ key: 'b1', discovery: 'Baseline' }),
    row({ key: 'old1', discovery: '', status: 'Applied' }),
  ]);
  assert.strictEqual(ctx.runCycle_(NOW), 2);
  assert.strictEqual(sent.length, 1);
  assert.match(sent[0].subject, /1 HIGH, 1 MEDIUM new jobs/);
  assert.strictEqual(sent[0].to, 'owner@example.com');
  assert.ok(sent[0].body.indexOf('[HIGH]') < sent[0].body.indexOf('[MEDIUM]'));
  assert.deepStrictEqual(Object.keys(props).sort(), ['notified:h1', 'notified:m1']);
});

test('email carries the destination URL from the HYPERLINK formula, location, type, PT time and sheet link', () => {
  const { ctx, sent } = load([row({ key: 'h1', employment: 'Internship', location: 'Seattle, WA' })]);
  ctx.runCycle_(NOW);
  const { body, htmlBody: html } = sent[0];
  assert.match(body, /https:\/\/jobs\.example\/h1/);
  assert.doesNotMatch(body, /\n {2}Apply\n/);
  assert.match(body, /Seattle, WA \| Internship \| discovered 2030-03-10 09:17:00 PDT/);
  assert.match(body, /Full tracker: https:\/\/docs\.google\.com\/spreadsheets\/d\/TEST/);
  assert.match(html, /<a href="https:\/\/jobs\.example\/h1">Apply<\/a>/);
});

test('rich-text links and plain URLs are used when there is no formula', () => {
  const { ctx } = load([], {});
  assert.strictEqual(ctx.urlFrom_('', 'https://rich.example/1', 'Apply'), 'https://rich.example/1');
  assert.strictEqual(ctx.urlFrom_('', null, 'https://plain.example/2'), 'https://plain.example/2');
  assert.strictEqual(ctx.urlFrom_('=HYPERLINK("https://f.example/3","Apply")', null, 'Apply'), 'https://f.example/3');
  assert.strictEqual(ctx.urlFrom_('', null, 'Apply'), '');
});

test('repeated runs do not resend; later jobs are picked up; no email when nothing qualifies', () => {
  const env = load([row({ key: 'h1' })]);
  assert.strictEqual(env.ctx.runCycle_(NOW), 1);
  assert.strictEqual(env.ctx.runCycle_(NOW), 0);
  env.grid.splice(1, 0, row({ key: 'h2', discovered: '2030-03-10 10:17:00 PDT' }));   // scanner inserts at row 2
  assert.strictEqual(env.ctx.runCycle_(NOW), 1);
  assert.strictEqual(env.sent.length, 2);
  assert.match(env.sent[1].body, /jobs\.example\/h2/);
  assert.doesNotMatch(env.sent[1].body, /jobs\.example\/h1/);
});

test('a failed send records nothing and the jobs are retried next run', () => {
  const env = load([row({ key: 'h1' })], { mailFails: 1 });
  assert.throws(() => env.ctx.runCycle_(NOW), /Service unavailable/);
  assert.deepStrictEqual(Object.keys(env.props), []);
  assert.strictEqual(env.ctx.runCycle_(NOW), 1);
  assert.strictEqual(env.sent.length, 1);
});

test('overlapping execution is skipped by the script lock', () => {
  const env = load([row({ key: 'h1' })], { locked: true });
  assert.strictEqual(env.ctx.notifyNewJobs(), 0);
  assert.strictEqual(env.sent.length, 0);
});

test('jobs discovered before the eligibility window are not emailed; state is pruned after retention', () => {
  const env = load([row({ key: 'old', discovered: '2030-02-01 09:00:00 PST' })],
    { props: { 'notified:gone': '2029-12-01T00:00:00.000Z', 'notified:recent': '2030-03-01T00:00:00.000Z' } });
  assert.strictEqual(env.ctx.runCycle_(NOW), 0);
  assert.deepStrictEqual(Object.keys(env.props), ['notified:recent']);
});

test('Pacific timestamps parse for PST and PDT', () => {
  const { ctx } = load([]);
  assert.strictEqual(ctx.parsePacific_('2030-01-15 09:00:00 PST'), Date.UTC(2030, 0, 15, 17, 0, 0));
  assert.strictEqual(ctx.parsePacific_('2030-07-15 09:00:00 PDT'), Date.UTC(2030, 6, 15, 16, 0, 0));
  assert.strictEqual(ctx.parsePacific_('12/16/2026'), null);
});

test('date-valued Discovered cells: Pacific display, eligibility window and no resend after migration', () => {
  const recent = new Date(Date.UTC(2030, 2, 10, 17, 17, 0));          // 10:17 PDT
  const stale = new Date(Date.UTC(2030, 1, 1, 17, 0, 0));
  const env = load([row({ key: 'd1' }), row({ key: 'old' }), row({ key: 'sent' })],
    { props: { 'notified:sent': '2030-03-09T00:00:00.000Z' } });
  env.grid[1][5] = recent; env.grid[2][5] = stale; env.grid[3][5] = recent;   // column F = Discovered
  assert.strictEqual(env.ctx.runCycle_(NOW), 1);
  assert.match(env.sent[0].body, /discovered 2030-03-10 10:17:00 PT/);
  assert.doesNotMatch(env.sent[0].body, /jobs\.example\/(old|sent)/);
});

test('the notifier never writes to the sheet, including manual columns', () => {
  const env = load([row({ key: 'h1' }), row({ key: 'x', discovery: '', status: 'Applied' })]);
  env.ctx.runCycle_(NOW);
  assert.deepStrictEqual(env.writes, []);
});

test('test email is labelled and does not mark jobs as sent', () => {
  const env = load([row({ key: 'h1' })]);
  env.ctx.sendTestEmail();
  assert.match(env.sent[0].subject, /^\[TEST\]/);
  assert.match(env.sent[0].body, /^TEST EMAIL/);
  assert.deepStrictEqual(Object.keys(env.props), []);
});
