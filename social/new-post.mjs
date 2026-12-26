// Create the next numbered post in posts/:
//   node new-post.mjs <name> [--from 002] [--card up|on|off|image]
// With --from it copies that post as a starting point (links and Dedication intro cleared); otherwise it
// starts from a blank template. Then edit the file and run `npm run review -- <number>`.
import { readdirSync } from 'node:fs';
import { Document } from 'yaml';
import { loadPosts, postsDir, readPostDoc, writePost, CARDS, POST_DEFAULTS } from './lib.mjs';

const args = process.argv.slice(2);
const flag = (name) => {
	const i = args.indexOf(`--${name}`);
	return i >= 0 ? args[i + 1] : undefined;
};
const name = args.find((a, i) => !a.startsWith('--') && !args[i - 1]?.startsWith('--'));
if (!name || !/^[a-z0-9-]+$/.test(name)) {
	console.error('Usage: npm run new -- <name> [--from 002] [--card up|on|off|image]   (name: lowercase letters, numbers, dashes)');
	process.exit(1);
}
const last = Math.max(0, ...readdirSync(postsDir).map((f) => Number(f.match(/^(\d{3})-/)?.[1] ?? 0)));
const id = `${String(last + 1).padStart(3, '0')}-${name}`;

let doc;
const from = flag('from');
if (from) {
	const src = loadPosts().find((p) => p.id === from || p.id.startsWith(`${from}-`));
	if (!src) throw new Error(`No post "${from}"`);
	doc = readPostDoc(src.id);
	for (const k of ['playlist', 'playlistName', 'playlistUrl', 'dedicationIntro', 'dedicationUrl']) doc.set(k, doc.createNode(''));
	doc.set('notes', doc.createNode([]));
} else {
	const card = flag('card') ?? 'up';
	if (!CARDS[card]) throw new Error(`--card must be one of ${Object.keys(CARDS).join(', ')}`);
	doc = new Document({ ...POST_DEFAULTS, card }, { schema: 'failsafe' });
}
writePost(id, doc);
console.log(`Created posts/${id}.yaml. Edit it, then: npm run review -- ${id.slice(0, 3)}`);
