// Runs tests/find_vectors.json against the matcher in web/reader.js (the part
// between the "find matcher" marks). Usage: node tests/find_vectors.js
"use strict";
var fs = require("fs"), path = require("path");
var src = fs.readFileSync(path.join(__dirname, "..", "preserved_translations", "web", "reader.js"), "utf8");
var a = src.indexOf("// --- find matcher (begin)"), b = src.indexOf("// --- find matcher (end)");
if (a < 0 || b < a) { console.error("find matcher marks not found in reader.js"); process.exit(2); }
var matchWords = new Function(src.slice(a, b) + "\nreturn matchWords;")();
var vectors = JSON.parse(fs.readFileSync(path.join(__dirname, "find_vectors.json"), "utf8"));
var bad = 0;
vectors.forEach(function (v) {
  var got = JSON.stringify(matchWords(v.words, v.query)), want = JSON.stringify(v.hits);
  if (got !== want) { bad++; console.error("FAIL " + v.name + ": got " + got + ", want " + want); }
});
console.log(vectors.length - bad + "/" + vectors.length + " find vectors pass");
process.exit(bad ? 1 : 0);
