import fs from 'node:fs';
import path from 'node:path';
import { writeCore } from '../vendor/skillrouter/dist/src/core.js';
import { buildIndexFrom, saveIndex } from '../vendor/skillrouter/dist/src/index.js';
import { routeSearch } from '../vendor/skillrouter/dist/src/routing.js';
import { findSkillForRead, readSkill } from '../vendor/skillrouter/dist/src/search.js';

const home = process.env.SKILLROUTER_HOME;
if (!home || Number(process.versions.node.split('.')[0]) < 20) {
    throw new Error('SkillRouter requires an isolated index directory and Node.js 20+.');
}

const request = JSON.parse(fs.readFileSync(0, 'utf8'));
const directories = new Map();
let skipped = 0;
for (const [index, entry] of request.entries.entries()) {
    const source = path.resolve(entry.path);
    let content;
    try {
        const stat = fs.lstatSync(source);
        if (!stat.isFile() || stat.size > 2 * 1024 * 1024 || path.basename(source) !== 'SKILL.md'
            || path.relative(source, fs.realpathSync(source)) !== '') {
            throw new Error('A registered skill changed before routing.');
        }
        content = fs.readFileSync(source, 'utf8').replace(/^\ufeff/, '');
    } catch {
        skipped += 1;
        continue;
    }
    // SkillRouter also walks children of a root skill. Present only registered files.
    const directory = path.join(home, String(index), path.basename(path.dirname(source)));
    fs.mkdirSync(directory, { recursive: true });
    fs.writeFileSync(path.join(directory, 'SKILL.md'), content, 'utf8');
    directories.set(fs.realpathSync(directory), entry);
}

const index = buildIndexFrom([...directories.keys()]);
const registryIds = new Map();
index.identityAliases = Object.create(null);
for (const skill of index.skills) {
    const entry = directories.get(skill.path);
    skill.id = skill.stableId;
    skill.name = entry.name;
    skill.aliases = [entry.id];
    index.identityAliases[entry.id] = skill.stableId;
    registryIds.set(skill.id, entry.id);
}
saveIndex(index);

if (request.action === 'search') {
    const preferred = new Set(request.preferred);
    writeCore([...registryIds].filter(([, entry]) => preferred.has(entry)).map(([id]) => id));
    const selected = await routeSearch(request.query, { k: request.limit, lexicalOnly: true });
    process.stdout.write(JSON.stringify({
        hits: selected.hits.map(hit => ({ id: registryIds.get(hit.skill.id), score: hit.score, weak: selected.weak })),
        skipped,
    }));
} else if (request.action === 'read') {
    const { matches } = findSkillForRead(request.reference);
    process.stdout.write(JSON.stringify({ content: matches.length === 1 ? readSkill(matches[0]) : null }));
} else {
    throw new Error('Unknown SkillRouter operation.');
}
