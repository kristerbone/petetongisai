// Bring every post file to the same schema: all fields present, in the same order (see POST_DEFAULTS in lib.mjs).
// Missing fields get their default; unknown fields are reported and kept at the end. Comments are kept.
// Run after editing by hand.
//   node format-posts.mjs
import { readFileSync, writeFileSync } from 'node:fs';
import { POST_DEFAULTS, postFiles, postPath, postText, readPostDoc } from './lib.mjs';

const fields = Object.keys(POST_DEFAULTS);
for (const f of postFiles()) {
	const id = f.replace(/\.yaml$/, '');
	const doc = readPostDoc(id);
	for (const [k, v] of Object.entries(POST_DEFAULTS)) if (!doc.has(k)) doc.set(k, doc.createNode(v));
	for (const [k, v] of Object.entries(POST_DEFAULTS.caption)) if (!doc.hasIn(['caption', k])) doc.setIn(['caption', k], doc.createNode(v));
	const unknown = Object.keys(doc.toJS()).filter((k) => !fields.includes(k));
	const order = [...fields, ...unknown];
	doc.contents.items.sort((a, b) => order.indexOf(String(a.key)) - order.indexOf(String(b.key)));
	const text = postText(doc);
	if (text !== readFileSync(postPath(id), 'utf8')) {
		writeFileSync(postPath(id), text);
		console.log(`formatted ${f}`);
	}
	if (unknown.length) console.warn(`${f}: unknown field(s) ${unknown.join(', ')}`);
}
