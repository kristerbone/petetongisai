// Shared helpers: find posts under posts/, fill in {placeholders}, check limits.
import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { isMap, isScalar, parseDocument, visit } from 'yaml';

export const here = path.dirname(fileURLToPath(import.meta.url));
export const postsDir = path.join(here, 'posts');
// up/on/off/playlist are the animated cards export.mjs renders; image is a ready-made picture (post.image, relative to the post file)
export const CARDS = { up: 'Coming up', on: 'On air', off: 'Off air', playlist: 'Playlist', image: 'Image' };
export const PLATFORMS = ['x', 'instagram'];
export const LIMITS = { x: 280, intro: 200 };

/** Read a YAML file as a Document, which keeps comments when written back. "failsafe" reads every value as text, so a title like 2026 stays a string. */
export function readYaml(file) {
	const doc = parseDocument(readFileSync(file, 'utf8'), { schema: 'failsafe' });
	const name = path.relative(here, file);
	if (doc.errors.length) throw new Error(`${name}: ${doc.errors[0].message}`);
	if (!isMap(doc.contents)) throw new Error(`${name}: expected "field: value" lines`);
	return doc;
}

/** The hosting Spotify account's public playlists, keyed by short slug (playlists.yaml). */
export const playlists = readYaml(path.join(here, 'playlists.yaml')).toJS().playlists;

/** Settings shared by every post: show time, BBC link (config.yaml). */
export const config = readYaml(path.join(here, 'config.yaml')).toJS();

/** Every post file has exactly these fields, in this order (`npm run format` enforces it); new posts start from these values. */
export const POST_DEFAULTS = {
	card: 'up',
	platforms: ['x', 'instagram'],
	screen: {},
	image: '',
	videoLine: '',
	dedicationIntro: '',
	playlist: '',
	playlistName: '',
	playlistUrl: '',
	dedicationUrl: '',
	caption: { x: '', instagram: '' },
	hashtags: [],
	notes: []
};

const POST_FILE = /^\d{3}-.+\.yaml$/;
export const postFiles = () => readdirSync(postsDir).filter((f) => POST_FILE.test(f)).sort();
export const postPath = (postId) => path.join(postsDir, `${postId}.yaml`);

/** Catch YAML slips that parse but mean something else, e.g. an unquoted {playlistName} (a map) or #tag (a comment). */
function checkShape(value, like, where) {
	const kind = (v) => (Array.isArray(v) ? 'a list' : v && typeof v === 'object' ? 'a group of fields' : 'text');
	if (kind(value) !== kind(like)) throw new Error(`${where} should be ${kind(like)}. Text containing ": " or " #", or starting with { or #, needs "quotes" or a |- block`);
	if (Array.isArray(value))
		value.forEach((v, i) => {
			checkShape(v, '', `${where} item ${i + 1}`);
			if (!v) throw new Error(`${where} item ${i + 1} is empty. An item starting with # needs "quotes"`);
		});
	else if (kind(value) === 'a group of fields') for (const [k, v] of Object.entries(value)) checkShape(v, like[k] ?? '', `${where}.${k}`);
}

/** One post file as a YAML Document, checked against POST_DEFAULTS. */
export function readPostDoc(postId) {
	const doc = readYaml(postPath(postId));
	const source = readFileSync(postPath(postId), 'utf8');
	const restOfLine = (node) => source.slice(node.range[1]).split('\n')[0];
	visit(doc, {
		// An unquoted " #" would silently cut the text short, so a comment can't share a line with a value
		Scalar(_, node) {
			if (node.comment && !node.type.startsWith('BLOCK') && restOfLine(node).includes('#'))
				throw new Error(`posts/${postId}.yaml: "${restOfLine(node).trim()}" is read as a comment, not text. Use "quotes" or a |- block; put real comments on their own line`);
		},
		// The parser ties a comment line below an empty field to that field, and would write it back on the same line; tie it to the next field instead
		Map(_, map) {
			map.items.forEach(({ value }, i) => {
				if (!isScalar(value) || value.value || !value.comment || restOfLine(value).includes('#')) return;
				const next = map.items[i + 1]?.key;
				if (next) next.commentBefore = [value.comment, next.commentBefore].filter(Boolean).join('\n');
				else map.comment = value.comment;
				value.comment = undefined;
			});
		}
	});
	// "notes:" with nothing after it means an empty list, not a mistake
	for (const [k, like] of Object.entries(POST_DEFAULTS)) if (typeof like === 'object' && doc.get(k) === '') doc.set(k, doc.createNode(like));
	const post = doc.toJS();
	for (const [k, like] of Object.entries(POST_DEFAULTS)) if (k in post) checkShape(post[k], like, `posts/${postId}.yaml: ${k}`);
	return doc;
}

/** Post Document to text: Pete's lines and captions as |- blocks, so they need no quotes or escapes and keep their line breaks. */
export function postText(doc) {
	for (const at of [['videoLine'], ['dedicationIntro'], ['caption', 'x'], ['caption', 'instagram']]) {
		const node = doc.getIn(at, true);
		if (isScalar(node)) node.type = node.value ? 'BLOCK_LITERAL' : 'PLAIN';
	}
	return doc.toString({ lineWidth: 0 });
}

export const writePost = (postId, doc) => writeFileSync(postPath(postId), postText(doc));

/** Every post (posts/NNN-name.yaml), in number order. A post's "playlist" key fills in its playlistName and playlistUrl unless they are set. */
export function loadPosts() {
	return postFiles().map((f) => {
		const id = f.replace(/\.yaml$/, '');
		const post = { id, dir: postsDir, ...readPostDoc(id).toJS() };
		if (post.playlist) {
			const pl = playlists[post.playlist];
			if (!pl) throw new Error(`${post.id}: no playlist "${post.playlist}" in playlists.yaml (have: ${Object.keys(playlists).join(', ')})`);
			post.playlistName ||= pl.title;
			post.playlistUrl ||= pl.url;
		}
		return post;
	});
}

/** Pick posts by number ("002") or full id ("002-nye-8pm-last-weeks-show"); no numbers means all. Returns [posts, restOfArgs, explicit]. */
export function pickPosts(args) {
	const all = loadPosts();
	const wanted = args.filter((a) => /^\d{3}(-.+)?$/.test(a));
	const rest = args.filter((a) => !wanted.includes(a));
	for (const w of wanted) if (!all.some((p) => p.id === w || p.id.startsWith(`${w}-`))) throw new Error(`No post "${w}"`);
	const posts = wanted.length ? all.filter((p) => wanted.some((w) => p.id === w || p.id.startsWith(`${w}-`))) : all;
	return [posts, rest, wanted.length > 0];
}

/** Replace {dedication}, {playlist}, {playlistName}, {time}, {bbc} in a caption or on-screen text. Unset values stay visible as {name}. */
export function fill(text, post) {
	const vars = {
		dedication: post.dedicationUrl,
		playlist: post.playlistUrl,
		playlistName: post.playlistName,
		time: config.time,
		bbc: config.bbcLink
	};
	return (text ?? '').replace(/\{(\w+)\}/g, (m, k) => vars[k] || m);
}

/** X counts every link as 23 characters. */
export const xLength = (text) => [...text.replace(/https?:\/\/\S+/g, 'x'.repeat(23))].length;

/** Things to fix before this post goes out. */
export function problems(post) {
	const out = [];
	if (!CARDS[post.card]) out.push(`card must be one of ${Object.keys(CARDS).join(', ')}`);
	// "platforms" (default both) says which captions this post needs
	for (const k of post.platforms ?? PLATFORMS) if (!post.caption?.[k]) out.push(`caption.${k} is empty`);
	if (post.caption?.x && xLength(fill(post.caption.x, post)) > LIMITS.x) out.push(`caption.x is over ${LIMITS.x} characters`);
	if (post.card === 'image' && !existsSync(path.resolve(post.dir, post.image ?? ''))) out.push('image file not found');
	for (const k of post.card === 'image' ? ['dedicationIntro'] : ['videoLine', 'dedicationIntro']) {
		if (!post[k]) out.push(`${k} is empty`);
		else if (post[k].length > LIMITS.intro) out.push(`${k} is over ${LIMITS.intro} characters (the site's Intro limit)`);
	}
	if ((post.hashtags?.length ?? 0) > 5) out.push('more than 5 hashtags (Instagram allows 5)');
	if (!post.playlistName) out.push('playlistName is empty');
	if (!post.playlistUrl) out.push('playlistUrl is empty');
	if (!post.dedicationUrl) out.push('dedicationUrl is empty');
	if (/\{\w+\}/.test(fill(post.caption?.x, post) + fill(post.caption?.instagram, post)))
		out.push('a caption still has an unfilled {placeholder}');
	return out;
}

export const audioPath = (postId) => path.join(here, 'audio', `${postId}.wav`);
export const hasAudio = (postId) => existsSync(audioPath(postId));
