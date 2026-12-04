// Ground truth for JavaScript and TypeScript repositories, from the TypeScript compiler API.
//
// Usage: node js_ground_truth.cjs REPO_ROOT < files.json
//   files.json is a JSON array of repository-relative source paths.
// Output: {"defs": {name: [[path, line, kind, qualified]]}, "calls": {name: [path]}}
//
// The `typescript` package must be resolvable (set NODE_PATH to its node_modules).
// Definitions: function declarations, class and object methods, variables initialised
// with a function or arrow, and `obj.name = function () {}` assignments.
// Calls: every call expression, keyed by the callee name (`a.b()` counts as `b`).
// A call to the enclosing function's own name is ignored, as in the Python truth.
"use strict";
const fs = require("fs");
const path = require("path");
const ts = require("typescript");

const root = process.argv[2];
const files = JSON.parse(fs.readFileSync(0, "utf8"));
// Prototype-less maps: callee names such as `constructor` or `toString` are ordinary keys.
const defs = Object.create(null);
const calls = Object.create(null);

function scriptKind(rel) {
  if (rel.endsWith(".tsx")) return ts.ScriptKind.TSX;
  if (rel.endsWith(".jsx")) return ts.ScriptKind.JSX;
  if (/\.(ts|mts|cts)$/.test(rel)) return ts.ScriptKind.TS;
  return ts.ScriptKind.JS;
}

function isFunctionLike(node) {
  return node && (ts.isArrowFunction(node) || ts.isFunctionExpression(node));
}

function memberName(name) {
  if (!name) return null;
  if (ts.isIdentifier(name) || ts.isPrivateIdentifier(name)) return name.text.replace(/^#/, "");
  if (ts.isStringLiteral(name)) return name.text;
  return null;
}

function addDef(name, rel, line, kind, qualified) {
  if (!name) return;
  (defs[name] = defs[name] || []).push([rel, line, kind, qualified]);
}

function addCall(name, rel) {
  if (!name) return;
  (calls[name] = calls[name] || new Set()).add(rel);
}

for (const rel of files) {
  let text;
  try {
    text = fs.readFileSync(path.join(root, rel), "utf8");
  } catch (error) {
    continue;
  }
  const source = ts.createSourceFile(rel, text, ts.ScriptTarget.Latest, true, scriptKind(rel));
  const lineOf = (node) => source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1;
  const functions = [];
  const classes = [];

  function visit(node) {
    let pushedFunction = null;
    let pushedClass = false;
    if (ts.isClassDeclaration(node) || ts.isClassExpression(node)) {
      classes.push(node.name ? node.name.text : "<anonymous>");
      pushedClass = true;
    } else if (ts.isFunctionDeclaration(node) && node.name) {
      addDef(node.name.text, rel, lineOf(node), "function", node.name.text);
      pushedFunction = node.name.text;
    } else if (ts.isMethodDeclaration(node)) {
      const name = memberName(node.name);
      const owner = ts.isClassLike(node.parent) ? classes[classes.length - 1] : null;
      addDef(name, rel, lineOf(node), "function", owner && name ? owner + "." + name : name);
      pushedFunction = name;
    } else if (
      ts.isVariableDeclaration(node) &&
      ts.isIdentifier(node.name) &&
      isFunctionLike(node.initializer)
    ) {
      addDef(node.name.text, rel, lineOf(node), "function", node.name.text);
      pushedFunction = node.name.text;
    } else if (
      ts.isBinaryExpression(node) &&
      node.operatorToken.kind === ts.SyntaxKind.EqualsToken &&
      ts.isPropertyAccessExpression(node.left) &&
      isFunctionLike(node.right)
    ) {
      const name = node.left.name.text;
      addDef(name, rel, lineOf(node), "function", node.left.getText(source));
      pushedFunction = name;
    }
    if (pushedFunction) functions.push(pushedFunction);

    if (ts.isCallExpression(node)) {
      let name = null;
      if (ts.isIdentifier(node.expression)) name = node.expression.text;
      else if (ts.isPropertyAccessExpression(node.expression)) name = node.expression.name.text;
      if (name && functions[functions.length - 1] !== name) addCall(name, rel);
    }

    ts.forEachChild(node, visit);
    if (pushedFunction) functions.pop();
    if (pushedClass) classes.pop();
  }
  visit(source);
}

const output = { defs, calls: Object.create(null) };
for (const [name, set] of Object.entries(calls)) output.calls[name] = Array.from(set).sort();
process.stdout.write(JSON.stringify(output));
