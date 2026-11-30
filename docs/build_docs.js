// Builds the Phase 3 report and the user manual (.docx). Run: NODE_PATH=<global node_modules> node build_docs.js
const fs = require('fs');
const path = require('path');
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell, ImageRun, HeadingLevel, AlignmentType,
  WidthType, BorderStyle, ShadingType, Footer, PageNumber, PageBreak,
} = require('docx');

const ROOT = '/home/claude/phase3';
const FONT = 'Calibri';
const results = JSON.parse(fs.readFileSync(path.join(ROOT, 'docs/results.json'), 'utf8'));
const OUT = process.argv[2] || path.join(ROOT, 'docs');

// ---------------------------------------------------------------- helpers
function runs(text, base = {}) {
  // **bold** and [[placeholder]] markup inside a string
  const out = [];
  const re = /(\*\*[^*]+\*\*|\[\[[^\]]+\]\])/g;
  let last = 0, m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) out.push(new TextRun({ text: text.slice(last, m.index), font: FONT, size: 22, ...base }));
    const tok = m[0];
    if (tok.startsWith('**')) out.push(new TextRun({ text: tok.slice(2, -2), font: FONT, size: 22, bold: true, ...base }));
    else out.push(new TextRun({ text: tok.slice(2, -2), font: FONT, size: 22, bold: true, highlight: 'yellow', ...base }));
    last = m.index + tok.length;
  }
  if (last < text.length) out.push(new TextRun({ text: text.slice(last), font: FONT, size: 22, ...base }));
  return out;
}
const p = (text, o = {}) => new Paragraph({ spacing: { after: 120, line: 276 }, alignment: o.align, keepNext: o.keepNext, children: runs(text, o.run || {}) });
const h1 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_1, keepNext: true, spacing: { before: 320, after: 140 }, children: [new TextRun({ text: t, font: FONT, size: 32, bold: true, color: '000000' })] });
const h2 = (t) => new Paragraph({ heading: HeadingLevel.HEADING_2, keepNext: true, spacing: { before: 220, after: 100 }, children: [new TextRun({ text: t, font: FONT, size: 26, bold: true, color: '000000' })] });
const bullet = (t) => new Paragraph({ numbering: { reference: 'bul', level: 0 }, spacing: { after: 60, line: 276 }, children: runs(t) });
const num = (t, ref = 'num1') => new Paragraph({ numbering: { reference: ref, level: 0 }, spacing: { after: 60, line: 276 }, children: runs(t) });
const code = (lines) => lines.map((l, i) => new Paragraph({
  spacing: { after: 0, line: 252 }, keepLines: true, keepNext: i < lines.length - 1,
  shading: { type: ShadingType.CLEAR, fill: 'F2F2F2' }, indent: { left: 120, right: 120 },
  children: [new TextRun({ text: l || ' ', font: 'Consolas', size: 18 })],
}));
const spacer = (n = 120) => new Paragraph({ spacing: { after: n }, children: [] });

const BORDER = { style: BorderStyle.SINGLE, size: 4, color: 'A6A6A6' };
const BORDERS = { top: BORDER, bottom: BORDER, left: BORDER, right: BORDER };
function table(headers, rows, widths, opts = {}) {
  const total = 9360;
  const w = widths.map((x) => Math.round((x / widths.reduce((a, b) => a + b, 0)) * total));
  const cell = (text, i, head) => new TableCell({
    borders: BORDERS, width: { size: w[i], type: WidthType.DXA },
    shading: head ? { type: ShadingType.CLEAR, fill: 'E7E7E7' } : undefined,
    margins: { top: 60, bottom: 60, left: 100, right: 100 },
    children: String(text).split('\n').map((line) => new Paragraph({ keepNext: !!head, spacing: { after: 20 },
      children: runs(line, { size: opts.size || 19, bold: head ? true : undefined }) })),
  });
  return new Table({
    width: { size: total, type: WidthType.DXA }, columnWidths: w,
    rows: [new TableRow({ tableHeader: true, cantSplit: true, children: headers.map((t, i) => cell(t, i, true)) }),
      ...rows.map((r) => new TableRow({ cantSplit: true, children: r.map((t, i) => cell(t, i, false)) }))],
  });
}
function pngSize(file) {
  const b = fs.readFileSync(file);
  return { w: b.readUInt32BE(16), h: b.readUInt32BE(20) };
}
function image(file, maxW = 600, maxH = 560) {
  const { w, h } = pngSize(file);
  let width = Math.min(maxW, w), height = Math.round((h * width) / w);
  if (height > maxH) { height = maxH; width = Math.round((w * height) / h); }
  return new Paragraph({ alignment: AlignmentType.CENTER, spacing: { before: 60, after: 60 }, keepNext: true,
    children: [new ImageRun({ type: 'png', data: fs.readFileSync(file), transformation: { width, height } })] });
}
const caption = (t) => new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 200 }, children: [new TextRun({ text: t, font: FONT, size: 19, italics: true })] });
const pageBreak = () => new Paragraph({ children: [new PageBreak()] });

function makeDoc(children) {
  return new Document({
    creator: 'FabInsight team',
    styles: { default: { document: { run: { font: FONT, size: 22 } } } },
    numbering: { config: [
      { reference: 'bul', levels: [{ level: 0, format: 'bullet', text: '•', alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 540, hanging: 270 } } } }] },
      { reference: 'num1', levels: [{ level: 0, format: 'decimal', text: '%1.', alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 540, hanging: 300 } } } }] },
      { reference: 'num2', levels: [{ level: 0, format: 'decimal', text: '%1.', alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 540, hanging: 300 } } } }] },
      { reference: 'num3', levels: [{ level: 0, format: 'decimal', text: '%1.', alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 540, hanging: 300 } } } }] },
    ] },
    sections: [{
      properties: { page: { size: { width: 12240, height: 15840 }, margin: { top: 1300, right: 1440, bottom: 1300, left: 1440 } } },
      footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [new TextRun({ children: ['Page ', PageNumber.CURRENT], font: FONT, size: 18 })] })] }) },
      children,
    }],
  });
}
const S = (f) => path.join(ROOT, 'docs/crops', f);
const A = (f) => path.join(ROOT, 'assets', f);
const ATTR = 'This data is provided by the Arizona Center for Integrative Modeling & Simulation for research and teaching purposes.';

function titleBlock(title, subtitle, extra = []) {
  return [
    spacer(1400),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 120 }, children: [new TextRun({ text: 'FabInsight', font: FONT, size: 72, bold: true })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 400 }, children: [new TextRun({ text: subtitle, font: FONT, size: 28 })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 120 }, children: [new TextRun({ text: title, font: FONT, size: 36, bold: true })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 600 }, children: [new TextRun({ text: 'CSE 412 Database Systems, Arizona State University, Fall 2026', font: FONT, size: 24 })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 40 }, children: [new TextRun({ text: 'Group members', font: FONT, size: 24, bold: true })] }),
    ...['Manjunadha Reddy Konda', 'Jacob Northcote', 'Kieran Lynch'].map((n) => new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 20 }, children: [new TextRun({ text: n, font: FONT, size: 24 })] })),
    spacer(400),
    ...extra,
  ];
}

// ================================================================ REPORT
function buildReport() {
  const c = [];
  const links = table(['Item', 'Link or file'], [
    ['YouTube demo video (5 minutes)', '[[PASTE YOUTUBE LINK HERE]]'],
    ['GitHub repository (code and database dump)', '[[PASTE GITHUB LINK HERE]]'],
    ['User manual', 'FabInsight_Phase3_User_Manual.pdf (submitted with this report)'],
    ['Database dump', 'db/fabinsight_full_dump.sql.gz in the repository (schema and data)'],
  ], [38, 62]);
  c.push(...titleBlock('Phase 3: Final Report', 'A natural-language query application for semiconductor fabrication simulation data', [links]));
  c.push(pageBreak());

  // 1
  c.push(h1('1. What We Built'));
  c.push(p('FabInsight is a web application that lets a person ask plain-English questions about the ACIMS Two-Stage Cascade Mini-Fab simulation data and get an answer without writing any SQL. It runs on top of the PostgreSQL database we created in Phase 2 (10 tables, 393,535 rows of simulation data from 18 experiments).'));
  c.push(p('The main screen is a chat. When a question is asked, an agent chooses among six tools, runs read-only queries against PostgreSQL, checks the numbers with a verification step, and replies in a few sentences together with a chart. Under every answer the user can open the table of data, the exact SQL that was run, and the list of tool calls the agent made. Three more screens round out the application: a dashboard of factory-wide charts, a data explorer for browsing all ten tables, and a schema page that shows the ER diagram and the tools.'));
  c.push(p('The agent can be powered by Claude, by Gemini, or by an offline planner that needs no API key. The offline planner is a rule-based stand-in that understands the seven example questions from our Phase 1 proposal. We added it so that the demo still works if there is no internet connection or if the free API quota runs out.'));

  // 2
  c.push(h1('2. How the Application Matches Phase 1 and Phase 2'));
  c.push(p('This section compares what we promised in the Phase 1 proposal with what the finished application does.', { keepNext: true }));
  c.push(h2('2.1 Functionality promised in Phase 1 (Section 1.2)'));
  c.push(table(['What we promised', 'Where it is in the application', 'Status'], [
    ['Answer natural-language questions over the database', 'Ask FabInsight screen: chat box, example question buttons, agent loop', 'Done'],
    ['Compare machines and experiments against each other', 'compute_metric (idle_pct, avg_turnaround, avg_throughput, jobs_summary) with bar charts', 'Done'],
    ['Flag bottlenecks and idle-time patterns', 'compute_metric bottleneck_score and idle_pct, plus the Dashboard charts', 'Done'],
    ['Show throughput and turnaround trends over time', 'throughput_trend and turnaround_trend, line charts, Trend explorer on the Dashboard', 'Done'],
    ['Sanity-check numeric answers before showing them', 'verify_result runs on every answer; the Verified badge shows the result', 'Done'],
    ['Chat-style interface with a table or chart when useful', 'Ask FabInsight screen: answer, chart, data table, SQL and agent steps', 'Done'],
  ], [34, 50, 16]));
  c.push(spacer());
  c.push(h2('2.2 The six tools (Phase 1, Section 3.1)'));
  c.push(table(['Tool', 'What it does in the final application'], [
    ['get_database_schema', 'Returns tables, columns, types, primary and foreign keys and row counts, plus short notes about the data (for example that machines A to E exist in two stages and F and G are shared).'],
    ['search_metadata', 'Turns plain text such as "machine E", "stage 2 lithography", "(6,0,0) demand profile" or "more than 500 steps" into exact experiment and component records.'],
    ['execute_sql', 'Runs one SELECT statement. Anything that is not a single SELECT is rejected before it reaches the database.'],
    ['compute_metric', 'Eight ready-made analyses that are not stored as a column: idle_pct, avg_turnaround, avg_throughput, throughput_trend, turnaround_trend, bottleneck_score, jobs_summary and cross_check.'],
    ['verify_result', 'Checks a result against domain rules: no negative turnaround, percentages between 0 and 100, solved jobs not above arrived jobs, transducer and run log agreeing, no empty result.'],
    ['visualize_result', 'Draws a line, bar or scatter chart of a result and shows it in the chat.'],
  ], [24, 76]));
  c.push(spacer(80));
  c.push(p('Two small changes from the Phase 1 design. First, verify_result and visualize_result take a result_id (a handle to a stored result) instead of the whole result, so that large result sets never have to be sent back through the language model. Second, compute_metric takes experiment folder names and machine letters, which the user actually speaks in, instead of raw component IDs.'));

  c.push(h2('2.3 The seven example requests (Phase 1, Section 1.5)'));
  c.push(p('We ran all seven requests through the finished application. The answers below are the application’s own output, and each one passed the verification step. The first six are exactly as written in the proposal. For the seventh we use the (6,0,0) profile, because it is the only profile with a run log; the proposal’s (0,6,0) experiment has no log.txt in the dataset we received, and the application says so when asked about it.'));
  const nm = ['1', '2', '3', '4', '5', '6', '7'];
  c.push(table(['#', 'Request', 'Answer from FabInsight', 'Tools used'],
    results.map((r, i) => [nm[i], r.q, r.answer, r.tools.join(', ')]), [4, 25, 46, 25], { size: 17 }));
  c.push(spacer());
  c.push(h2('2.4 Database operations (Phase 1, Section 1.6)'));
  c.push(table(['Operation we said the agent would need', 'How the application does it'], [
    ['Filtering by experiment, component, machine, segment, stage and time range', 'search_metadata resolves the names; compute_metric accepts experiment, machines, stage, segment and min_total_steps filters.'],
    ['Aggregation (AVG, SUM, COUNT, MAX, MIN)', 'Used inside the compute_metric queries and available to the agent through execute_sql.'],
    ['Joins across Experiment, Component and its subtypes, ProcessUnitState and TransducerReading', 'Every metric joins at least three of these tables. The SQL is shown under each answer.'],
    ['Derived metrics (idle percentage, bottleneck ranking)', 'idle_pct and bottleneck_score in compute_metric.'],
    ['Time-ordered queries for trends', 'The trend metrics sample about 60 points from the readings, ordered by time_step.'],
    ['Cross-validation against the run log', 'cross_check compares the whole-factory turnaround from the transducer with the run_log summary.'],
  ], [42, 58]));
  c.push(spacer());
  c.push(h2('2.5 The Phase 2 database'));
  c.push(p('The application uses the Phase 2 database as it was delivered. All ten tables can be browsed on the Data Explorer screen. The built-in metrics read from experiment, component, machine, process_unit_state, transducer_reading and run_log; station and routes are available to the agent through execute_sql. The application connects with a separate read-only database role, so it cannot change any table, which matches the Phase 1 statement that nothing in this project writes back to the database. The INSERT, UPDATE and DELETE statements from Phase 2 are not part of the application for the same reason.'));
  c.push(h2('2.6 Differences from the plan'));
  c.push(bullet('We did not use LangChain or LangGraph. Six tools did not need a framework, so the agent loop is a short piece of our own Python.'));
  c.push(bullet('The interface is a Streamlit web page, as the proposal suggested. Charts are drawn with Plotly.'));
  c.push(bullet('We added the Dashboard, Data Explorer and Schema screens, and the offline planner. These were not in the proposal.'));

  // 3
  c.push(h1('3. Architecture'));
  c.push(image(A('architecture.png'), 610, 330));
  c.push(caption('Figure 1. FabInsight architecture. The language model only reaches PostgreSQL through the six tools.'));
  c.push(p('**Agent loop.** The question goes to the answer engine together with the six tool definitions. The engine replies either with the final answer or with one or more tool calls. We run the calls, send the results back, and repeat for at most eight rounds. Every call is recorded (tool, arguments, result summary, time) and shown to the user under Agent steps.'));
  c.push(p('**Answer engines.** Claude and Gemini are called through their Python SDKs with the same tool definitions. The offline planner follows the same loop, but a set of rules picks the tool calls and writes the answer from the results.'));
  c.push(p('**Safety.** The language model can never write to the database, for four separate reasons:'));
  c.push(bullet('The application logs in as fabinsight_ro, a database role that only has SELECT permission.'));
  c.push(bullet('Every connection is a read-only session, and every query has a 20 second timeout and a 500 row limit.'));
  c.push(bullet('execute_sql accepts exactly one SELECT (or WITH ... SELECT) statement and rejects INSERT, UPDATE, DELETE, DROP, COPY, multiple statements and similar keywords.'));
  c.push(bullet('Results are kept in the application, and the model only sees the first rows plus a handle, so big tables are never pasted back through it.'));
  c.push(p('**Verification.** Before an answer is shown, verify_result checks the data. The answer gets a green Verified badge if all checks pass and a red Check failed badge with the reason if not. The system prompt tells the model to call verify_result on every answer.'));

  // 4
  c.push(h1('4. The Interface'));
  c.push(p('The application has four screens, chosen with the buttons under the title. The sidebar is always visible and holds the answer-engine choice, the example questions and the database status.'));
  c.push(h2('4.1 Ask FabInsight'));
  c.push(image(S('q2_trend.png'), 560, 560));
  c.push(caption('Figure 2. An answer with a chart, a verification badge, and the SQL and agent steps expanded.'));
  c.push(h2('4.2 Dashboard'));
  c.push(image(S('view_dashboard.png'), 460, 640));
  c.push(caption('Figure 3. Dashboard: four factory-wide charts and the trend explorer.'));
  c.push(h2('4.3 Data Explorer'));
  c.push(image(S('view_data.png'), 540, 420));
  c.push(caption('Figure 4. Data Explorer: any of the ten tables, optionally filtered by experiment, with CSV download.'));
  c.push(h2('4.4 Schema and Tools'));
  c.push(p('This screen shows the ER diagram from Phase 1, the final column list of every table with its keys and row counts, and a description of the six tools. The diagram is the Phase 1 version; some column names were refined in Phase 2, so the table list on this screen is the authoritative schema.'));

  // 5
  c.push(h1('5. Testing'));
  c.push(p('We wrote 34 automated tests (pytest) that run against the real database. All of them pass.', { keepNext: true }));
  c.push(table(['Area', 'Tests', 'What is checked'], [
    ['Read-only safety', '11', 'Nine kinds of write or unsafe statements are rejected; plain SELECT and WITH queries are accepted; the database session itself refuses a DELETE even without the validator.'],
    ['get_database_schema', '1', 'All ten tables are listed; machine has the right primary and foreign key.'],
    ['search_metadata', '3', 'Folder names, machine letters, demand profile (6,0,0), "more than 500 steps", stage and segment.'],
    ['execute_sql', '1', 'Valid query works; a write and a wrong column name both return an error instead of crashing.'],
    ['compute_metric', '6', 'Results equal the Phase 2 numbers: idle D 92.1%, C 81.2% ...; A 45.9% vs B 52.3%; Stage 2 bottleneck is E; transducer and run log agree at 2222.09; trend has 60 points.'],
    ['verify_result', '3', 'Good data passes; negative turnaround, a percentage of 140 and solved above arrived are all caught; custom rules work.'],
    ['visualize_result', '1', 'A chart is created from a stored result; an empty context returns an error.'],
    ['Agent loop (offline)', '8', 'All seven example requests give the expected answer, tool sequence and a passed verification; an unsupported question is declined politely.'],
  ], [24, 8, 68]));
  c.push(spacer(80));
  c.push(p('We also installed the database from the dump on a clean PostgreSQL server using the setup script, ran every screen of the application in a browser, and tested the Claude and Gemini connections against local mock servers to check how requests are built, how tool calls are read, and how results are returned to the model.'));

  // 6
  c.push(h1('6. Limitations and Future Work'));
  c.push(bullet('The offline planner only understands the seven example question types. Open questions need a Claude or Gemini key, and the free tiers have rate limits.'));
  c.push(bullet('Only 5 of the 18 experiments have a run log, and two CSV files were missing from the dataset we received, so questions about arrived and solved jobs and the cross-check cover those 5 experiments.'));
  c.push(bullet('Turnaround and throughput in the data are running values. Averages over time steps are a simple summary; the final value in the run log is the official figure.'));
  c.push(bullet('The conversation keeps the last six messages for follow-up questions. The application has no user accounts and is meant to be run locally.'));
  c.push(bullet('Possible next steps: time-weighted averages, a second agent for verification, saved conversations, and deployment on a server.'));

  // 7
  c.push(h1('7. Individual Contributions'));
  c.push(p('[[EDIT BEFORE SUBMITTING: replace each bracket with what that person actually did.]]'));
  c.push(table(['Team member', 'Contribution'], [
    ['Manjunadha Reddy Konda', '[[describe contribution]]'],
    ['Jacob Northcote', '[[describe contribution]]'],
    ['Kieran Lynch', '[[describe contribution]]'],
  ], [28, 72]));
  c.push(spacer());

  // 8
  c.push(h1('8. Running the Application'));
  c.push(p('The full steps are in the README and in the user manual. In short:'));
  c.push(...code(['brew services start postgresql@14', 'python3 -m venv .venv && source .venv/bin/activate', 'pip install -r requirements.txt', './db/setup_db.sh', 'streamlit run streamlit_app.py']));
  c.push(spacer(80));
  c.push(p('The application opens at http://localhost:8501. To use Claude or Gemini, paste an API key in the sidebar; otherwise choose the offline demo planner.'));

  // 9
  c.push(h1('Data Source and Attribution'));
  c.push(p('Dataset: ACIMS Two-Stage Cascade Mini-Fab simulation data (Semiconductor Fabrication Factory), provided by the Arizona Center for Integrative Modeling & Simulation (ACIMS), School of Computing and Augmented Intelligence, Arizona State University. Point of contact: Hessam S. Sarjoughian.'));
  c.push(p('Required attribution statement: “' + ATTR + '”'));
  c.push(p('Use of this data is limited to the academic purposes of this course under the ACIMS Data Policy. The raw CSV files are not included in our code or submission.'));
  return makeDoc(c);
}

// ================================================================ USER MANUAL
function buildManual() {
  const c = [];
  c.push(...titleBlock('User Manual', 'Ask questions about the Two-Stage Mini-Fab simulation in plain English'));
  c.push(pageBreak());

  c.push(h1('1. What FabInsight Does'));
  c.push(p('FabInsight answers questions about a simulated semiconductor factory. You type a question such as "Which machines are idle more than 50% of the time?". The application finds the answer in a PostgreSQL database, checks the numbers, and replies in plain English with a chart. You never need to write SQL.'));
  c.push(p('The data comes from 18 simulation runs ("experiments") of a factory with seven machines (A to G), organised in two stages. Each run has a different demand profile, shown in its name: for example 12-18-6-1541 means 12 lots of product A, 18 of product B, 6 test wafers and 1541 simulation steps.'));

  c.push(h1('2. Before You Start'));
  c.push(bullet('A computer with Python 3.10 or newer and PostgreSQL 14 or newer.'));
  c.push(bullet('The FabInsight folder (from our GitHub repository or the zip file).'));
  c.push(bullet('Optional: an API key for Claude or Gemini. Without a key you can still use the offline demo planner.'));

  c.push(h1('3. Installing and Starting'));
  c.push(p('Open a terminal in the FabInsight folder and run these commands one after another. You only need steps 1 to 3 the first time.'));
  c.push(num('Start PostgreSQL (macOS with Homebrew): ', 'num1'));
  c.push(...code(['brew services start postgresql@14']));
  c.push(num('Install the Python packages:', 'num1'));
  c.push(...code(['python3 -m venv .venv && source .venv/bin/activate', 'pip install -r requirements.txt']));
  c.push(num('Create the database from the dump (takes about 10 seconds):', 'num1'));
  c.push(...code(['./db/setup_db.sh']));
  c.push(num('Start the application:', 'num1'));
  c.push(...code(['streamlit run streamlit_app.py']));
  c.push(p('Your web browser opens at http://localhost:8501. The next time, you only need to start PostgreSQL (if it is not running), activate the virtual environment and run the last command.'));

  c.push(h1('4. The Screen'));
  c.push(image(S('01_landing.png'), 600, 420));
  c.push(caption('Figure 1. The start screen.'));
  c.push(bullet('**Sidebar, left:** choose the answer engine, click an example question, clear the conversation, and see the database status. A green "Database connected" label means everything is working.'));
  c.push(bullet('**View buttons, top:** switch between Ask FabInsight, Dashboard, Data Explorer and Schema and Tools.'));
  c.push(bullet('**Chat box, bottom:** type your question and press Enter.'));

  c.push(h1('5. Choosing the Answer Engine'));
  c.push(image(S('../screens/02_engine_claude.png'), 230, 560));
  c.push(caption('Figure 2. Sidebar with Claude selected. Paste your API key in the box that appears.'));
  c.push(table(['Choice', 'When to use it', 'What you need'], [
    ['Offline demo planner', 'Quick demos, no internet, or when an API quota is used up. Answers the seven example question types only.', 'Nothing'],
    ['Claude', 'Any question about the data.', 'An Anthropic API key (console.anthropic.com). Paste it into the key box, or set ANTHROPIC_API_KEY before starting.'],
    ['Gemini', 'Any question about the data; the free tier is usually enough.', 'A Google AI Studio key (aistudio.google.com). Paste it into the key box, or set GEMINI_API_KEY before starting.'],
  ], [22, 46, 32]));
  c.push(spacer(80));
  c.push(p('The model name can be changed in the Model box if you want to try a different one. The key is only kept for the current session and is not saved to disk.'));

  c.push(h1('6. Asking a Question'));
  c.push(num('Make sure the Ask FabInsight view is selected.', 'num2'));
  c.push(num('Click one of the example questions in the sidebar, or type your own in the chat box and press Enter.', 'num2'));
  c.push(num('Watch the "Agent is working" box. It lists each tool the agent uses. This usually takes a few seconds.', 'num2'));
  c.push(num('Read the answer, then look at the chart and the green Verified badge.', 'num2'));
  c.push(image(S('q1_turnaround.png'), 560, 520));
  c.push(caption('Figure 3. An answer to "Which machine has the highest average turnaround time across all 18 experiments?".'));
  c.push(h2('Reading an answer'));
  c.push(table(['Part of the answer', 'What it means'], [
    ['Text answer', 'A short explanation with the actual numbers and machine or experiment names.'],
    ['Verified badge (green)', 'The numbers passed the sanity checks, for example no negative times and percentages between 0 and 100. A red "Check failed" badge lists what went wrong, so do not rely on that answer.'],
    ['Chart', 'Bar chart for comparisons, line chart for trends over time. Hover over it to see exact values.'],
    ['Data behind the answer', 'Click to see the table of rows that the answer is based on.'],
    ['SQL that was run', 'Click to see the exact database query. You can copy it into psql to check it.'],
    ['Agent steps', 'Click to see every tool the agent called, what it asked for and what came back.'],
  ], [30, 70]));
  c.push(spacer());
  c.push(image(S('q2_trend.png'), 560, 560));
  c.push(caption('Figure 4. A trend question with the SQL and agent steps opened.'));

  c.push(h2('More example questions'));
  c.push(p('These all work in every answer engine. The numbers shown are what the application returned.', { keepNext: true }));
  c.push(table(['Question', 'Try it to see'], [
    ['Which machine has the highest average turnaround time across all 18 experiments?', 'Machine A is slowest at about 339 time units'],
    ['Show the throughput trend over time for machine E in experiment 12-18-6-1541.', 'A line chart for machine E in both stages'],
    ['Compare the percentage of idle time between machines A and B for experiments with more than 500 simulation steps.', 'B 52.3% idle, A 45.9% idle'],
    ['Which experiment configuration produced the most solved jobs in the cascade factory?', 'Four experiments tie at 36 of 36 jobs'],
    ['Find the bottleneck machine in Stage 2.', 'Machine E (Stage 2) has the lowest throughput per queued job'],
    ['List all machines that spent more than 50% of their time idle.', 'All seven, led by D at 92.1%'],
    ['For the (6,0,0) demand profile, does the transducer turnaround match the run log?', 'Both show 2,222.09'],
  ], [62, 38]));
  c.push(spacer(80));
  c.push(p('With Claude or Gemini you can also ask follow-up questions ("and for stage 1?"), because the last few messages are sent along with each new question. The offline planner treats every question on its own.'));
  c.push(image(S('q5_bottleneck.png'), 540, 480));
  c.push(caption('Figure 5. Stage 2 bottleneck: the lowest bar is the bottleneck.'));

  c.push(h1('7. Dashboard'));
  c.push(p('Click Dashboard for an overview that needs no typing: idle time by machine, average turnaround by machine, the Stage 2 bottleneck score, and arrived versus solved jobs. Under them, the Trend explorer draws throughput or turnaround over time for any experiment and machine. Choose the experiment and machine in the boxes and the metric with the buttons.'));
  c.push(image(S('view_dashboard.png'), 470, 640));
  c.push(caption('Figure 6. Dashboard.'));

  c.push(h1('8. Data Explorer'));
  c.push(p('Click Data Explorer to look at the raw tables. Pick a table, optionally an experiment (for the three big tables), and the number of rows (10 to 500). The line above the table shows how many rows the table has in total. Use "Download these rows as CSV" to save what you see.'));
  c.push(image(S('view_data.png'), 540, 420));
  c.push(caption('Figure 7. Data Explorer showing transducer_reading.'));

  c.push(h1('9. Schema and Tools'));
  c.push(p('This view shows the ER diagram, every table with its columns and keys (click a table name to open it), and the six tools the agent uses. It is useful when you want to know what questions the data can answer.'));
  c.push(image(S('view_schema_top.png'), 540, 620));
  c.push(caption('Figure 8. Schema and Tools.'));

  c.push(h1('10. Troubleshooting'));
  c.push(table(['What you see', 'What to do'], [
    ['"Database unavailable" in the sidebar', 'PostgreSQL is not running or the database is not set up. Run brew services start postgresql@14 and then ./db/setup_db.sh.'],
    ['"The API key was rejected"', 'Check that you copied the whole key and picked the matching engine (Claude key for Claude, Google key for Gemini).'],
    ['"The model’s rate limit or free quota was reached"', 'Wait a minute and ask again, or switch to the offline demo planner.'],
    ['"That model name was not found"', 'Change the name in the Model box to one your key can use.'],
    ['"I’m running in offline demo mode ..."', 'The offline planner only knows the seven example question types. Use an example button, or choose Claude or Gemini.'],
    ['A red "Check failed" badge', 'The verification step found something odd in the numbers. Read the reason, then rephrase the question.'],
    ['No run-log data for an experiment', 'Only 5 of the 18 experiments have a run log: 12-18-6-1541, 12-24-0-1417, 27-0-9-1496, 36-0-0-1307 and 6-0-0-235.'],
  ], [34, 66]));
  c.push(spacer());
  c.push(p('Machines F and G are shared between the two stages, so they have no stage number. Machines A to E appear twice, as "(Stage 1)" and "(Stage 2)".'));

  c.push(h1('Data Source'));
  c.push(p(ATTR));
  return makeDoc(c);
}

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  fs.writeFileSync(path.join(OUT, 'FabInsight_Phase3_Report.docx'), await Packer.toBuffer(buildReport()));
  fs.writeFileSync(path.join(OUT, 'FabInsight_Phase3_User_Manual.docx'), await Packer.toBuffer(buildManual()));
  console.log('built');
})();
