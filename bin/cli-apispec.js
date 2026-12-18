#!/usr/bin/env node
// Installer for the cli-apispec Claude Code skill and its Python CLI.
//   npx cli-apispec [install] [--project] [--skill-only|--cli-only]
//   npx cli-apispec uninstall [--project]
// No npm dependencies: Node 18+ and Python 3.10+ only.
"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");

const SKILL = "cli-apispec";
const BINS = ["cli-apispec", "cli-anything-apidog"]; // browser, editor
const BIN = BINS[1];
const PKG_DIR = path.resolve(__dirname, "..");
const IS_WIN = process.platform === "win32";

const HELP = `Usage: npx cli-apispec [command] [options]

Commands:
  install      Install the cli-apispec and cli-anything-apidog commands and the skill (default)
  uninstall    Remove both

Options:
  --project      Use ./.claude/skills instead of ~/.claude/skills
  --skill-only   Only copy SKILL.md
  --cli-only     Only install the ${BIN} command
  --python PATH  Python 3.10+ interpreter to use (default: python3, then python)
  -h, --help     Show this help`;

function parseArgs(argv) {
  const opts = { command: "install", project: false, skill: true, cli: true, python: null };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "install" || a === "uninstall") opts.command = a;
    else if (a === "--project") opts.project = true;
    else if (a === "--skill-only") opts.cli = false;
    else if (a === "--cli-only") opts.skill = false;
    else if (a === "--python") opts.python = argv[++i];
    else if (a === "-h" || a === "--help") opts.command = "help";
    else fail(`Unknown argument: ${a}\n\n${HELP}`);
  }
  if (!opts.skill && !opts.cli) fail("--skill-only and --cli-only cannot be combined");
  return opts;
}

function fail(msg) {
  console.error(`✗ ${msg}`);
  process.exit(1);
}

function log(msg) {
  console.log(msg);
}

function run(cmd, args, quiet = false) {
  const r = spawnSync(cmd, args, { stdio: quiet ? "pipe" : "inherit", encoding: "utf8" });
  return r.status === 0 ? (r.stdout || "") : null;
}

function paths(opts) {
  const home = os.homedir();
  const dataHome = IS_WIN
    ? path.join(process.env.LOCALAPPDATA || path.join(home, "AppData", "Local"), SKILL)
    : path.join(process.env.XDG_DATA_HOME || path.join(home, ".local", "share"), SKILL);
  const venv = path.join(dataHome, "venv");
  return {
    skillDir: path.join(opts.project ? process.cwd() : home, ".claude", "skills", SKILL),
    venv,
    venvBin: path.join(venv, IS_WIN ? "Scripts" : "bin"),
    binDir: IS_WIN ? path.join(venv, "Scripts") : path.join(home, ".local", "bin"),
  };
}

function findPython(preferred) {
  const candidates = preferred ? [preferred] : IS_WIN ? ["py", "python", "python3"] : ["python3", "python"];
  for (const py of candidates) {
    const v = run(py, ["-c", "import sys; print('%d.%d' % sys.version_info[:2])"], true);
    if (!v) continue;
    const [maj, min] = v.trim().split(".").map(Number);
    if (maj > 3 || (maj === 3 && min >= 10)) return py;
    log(`  skipping ${py} (Python ${v.trim()}, need 3.10+)`);
  }
  fail("Python 3.10+ not found. Install it, or pass --python /path/to/python3.");
}

function installSkill(p) {
  fs.mkdirSync(p.skillDir, { recursive: true });
  fs.copyFileSync(path.join(PKG_DIR, "SKILL.md"), path.join(p.skillDir, "SKILL.md"));
  log(`✓ Skill copied to ${p.skillDir}`);
}

function installCli(p, opts) {
  const py = findPython(opts.python);
  log(`• Creating virtualenv in ${p.venv}`);
  fs.rmSync(p.venv, { recursive: true, force: true });
  fs.mkdirSync(path.dirname(p.venv), { recursive: true });
  if (run(py, ["-m", "venv", p.venv]) === null) {
    fail("Could not create a virtualenv (on Debian/Ubuntu: sudo apt install python3-venv)");
  }
  // Build from a temporary copy: the npx cache may be read-only and pip writes build files.
  const src = fs.mkdtempSync(path.join(os.tmpdir(), `${SKILL}-`));
  try {
    for (const entry of ["setup.py", "cli_anything"]) {
      fs.cpSync(path.join(PKG_DIR, entry), path.join(src, entry), { recursive: true });
    }
    log("• Installing the Python package (click, prompt-toolkit, PyYAML)");
    const pip = path.join(p.venvBin, IS_WIN ? "python.exe" : "python");
    if (run(pip, ["-m", "pip", "install", "--quiet", "--disable-pip-version-check", src]) === null) {
      fail("pip install failed (see the output above)");
    }
  } finally {
    fs.rmSync(src, { recursive: true, force: true });
  }

  for (const name of BINS) {
    const target = path.join(p.venvBin, IS_WIN ? `${name}.exe` : name);
    if (!IS_WIN) {
      fs.mkdirSync(p.binDir, { recursive: true });
      const link = path.join(p.binDir, name);
      fs.rmSync(link, { force: true });
      fs.symlinkSync(target, link);
    }
    log(`✓ ${name} installed (${IS_WIN ? target : path.join(p.binDir, name)})`);
  }

  const onPath = (process.env.PATH || "").split(path.delimiter).map((d) => path.resolve(d));
  if (!onPath.includes(path.resolve(p.binDir))) {
    log(`! ${p.binDir} is not on your PATH. Add it, e.g.:`);
    log(IS_WIN ? `    setx PATH "%PATH%;${p.binDir}"` : `    echo 'export PATH="${p.binDir}:$PATH"' >> ~/.bashrc`);
  }
}

function uninstall(p, opts) {
  if (opts.skill) {
    fs.rmSync(p.skillDir, { recursive: true, force: true });
    log(`✓ Removed skill ${p.skillDir}`);
  }
  if (opts.cli) {
    for (const name of BINS) {
      const link = path.join(p.binDir, name);
      try {
        // Only remove the link if it is ours (points into our venv).
        if (!IS_WIN && fs.readlinkSync(link).startsWith(p.venv)) fs.rmSync(link, { force: true });
      } catch (_) { /* not a symlink or missing */ }
    }
    fs.rmSync(path.dirname(p.venv), { recursive: true, force: true });
    log(`✓ Removed ${BINS.join(", ")} and ${path.dirname(p.venv)}`);
  }
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.command === "help") return log(HELP);
  const p = paths(opts);
  if (opts.command === "uninstall") return uninstall(p, opts);
  if (opts.cli) installCli(p, opts);
  if (opts.skill) installSkill(p);
  log(`\nDone. In a project folder run: cli-apispec   (browse/create APIs)` +
      `\nEdit from scripts/agents: ${BIN} --help` +
      (opts.skill ? `\nClaude Code picks up /${SKILL} in a new session.` : ""));
}

main();
