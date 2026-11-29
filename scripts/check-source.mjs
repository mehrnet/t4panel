import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import ts from "typescript";

const scopes = ["api/src", "contracts/src", "web/src"];
let fileCount = 0;
let sourceLines = 0;
let maxFunctionLines = 0;

function checkSource(path) {
  const content = readFileSync(path, "utf8");
  const source = ts.createSourceFile(path, content, ts.ScriptTarget.Latest, true);
  const lines = source.getLineStarts().length - Number(content === "" || content.endsWith("\n"));
  if (lines > 250) throw new Error(path + ": " + lines + " lines exceeds 250");
  fileCount += 1;
  sourceLines += lines;

  function visit(node) {
    if (ts.isFunctionLike(node) && node.body) {
      const first = source.getLineAndCharacterOfPosition(node.getStart(source)).line;
      const last = source.getLineAndCharacterOfPosition(node.end).line;
      const length = last - first + 1;
      if (length > 50) {
        throw new Error(path + ":" + (first + 1) + ": " + length + " lines exceeds 50");
      }
      maxFunctionLines = Math.max(maxFunctionLines, length);
    }
    ts.forEachChild(node, visit);
  }

  visit(source);
}

for (const scope of scopes) {
  for (const entry of readdirSync(scope, { recursive: true, withFileTypes: true })) {
    if (entry.isFile() && /\.tsx?$/.test(entry.name)) {
      checkSource(join(entry.parentPath, entry.name));
    }
  }
}

console.log(JSON.stringify({ files: fileCount, sourceLines, maxFunctionLines }));
