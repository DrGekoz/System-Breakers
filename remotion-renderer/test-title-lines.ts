// Unit test the 2..5 words-per-line rule from RedditTitleCard.tsx.
const MIN_WORDS_PER_LINE = 2;
const MAX_WORDS_PER_LINE = 5;

const wrapWordsInto = (words: string[], min: number, max: number): string[] => {
  if (!words.length) return [''];
  const out: string[] = [];
  let i = 0;
  while (i < words.length) {
    let take = Math.min(max, words.length - i);
    if (take < words.length - i && words.length - i - take === 1) take -= 1;
    if (take < min) take = Math.min(min, words.length - i);
    out.push(words.slice(i, i + take).join(' '));
    i += take;
  }
  return out;
};

const AVERAGE_ADVANCE = 0.46, MAX_FONT = 86, MIN_FONT = 42;
const fitLines = (lines: string[], safeWidth: number) => {
  const longest = Math.max(...lines.map(s => s.length), 1);
  const size = Math.max(MIN_FONT, Math.min(MAX_FONT, Math.floor(safeWidth / (longest * AVERAGE_ADVANCE))));
  return { lines, size };
};

const layoutText = (text: string, kind: 'warning' | 'story', safeWidth: number) => {
  const body = (t: string): string => t.replace(/^\s*warning\s*:\s*/i, '').trim();
  const wrapAll = (t: string): string[] => {
    const paras = t.split('\n').map(p => p.trim()).filter(Boolean);
    const words = paras.join(' ').split(/\s+/).filter(Boolean);
    return wrapWordsInto(words, MIN_WORDS_PER_LINE, MAX_WORDS_PER_LINE);
  };
  if (kind === 'warning') {
    const lines = ['WARNING:', ...wrapAll(body(text))];
    return fitLines(lines, safeWidth);
  }
  if (text.includes('\n')) return fitLines(wrapAll(text), safeWidth);
  const words = text.split(/\s+/).filter(Boolean);
  if (!words.length) return fitLines([text], safeWidth);
  return fitLines(wrapWordsInto(words, MIN_WORDS_PER_LINE, MAX_WORDS_PER_LINE), safeWidth);
};

const SAFE = 2560 * 0.82;
let fail = 0;

const check = (name: string, res: {lines: string[], size: number}, expectFirstIsWarning?: boolean) => {
  const lines = res.lines, size = res.size;
  const errs: string[] = [];
  lines.forEach((l, i) => {
    const n = l.trim().split(/\s+/).filter(Boolean).length;
    if (i === 0 && expectFirstIsWarning) {
      if (l.trim() !== 'WARNING:') errs.push(`line0 is "${l.trim()}" not WARNING:`);
    } else if (n < MIN_WORDS_PER_LINE) errs.push(`L${i} has ${n} word(s): "${l.trim()}"`);
    else if (n > MAX_WORDS_PER_LINE) errs.push(`L${i} has ${n} words: "${l.trim()}"`);
  });
  if (size < MIN_FONT) errs.push(`size ${size} below floor`);
  if (size > MAX_FONT) errs.push(`size ${size} above cap`);
  if (errs.length) { fail++; console.log(`FAIL ${name}\n   ` + errs.join('\n   ')); }
  else console.log(`ok   ${name}  size=${size}\n     ${lines.join(' / ')}`);
};

// Real-ish cases
check('short story title (2w)', layoutText('Eating Alone', 'story', SAFE));
check('3 words', layoutText('The Hospice', 'story', SAFE));
check('6 words -> must split', layoutText('The Florida Man Who Was Kidnapped', 'story', SAFE));
check('11 words -> 3 lines', layoutText('He wont build Phase Two Gerald Took My Brother Down The Street', 'story', SAFE));
check('21 words -> 5 lines', layoutText(Array(21).fill('word').join(' '), 'story', SAFE));
check('exactly 5', layoutText('one two three four five', 'story', SAFE));
check('exactly 6', layoutText('one two three four five six', 'story', SAFE));
check('1 word story title', layoutText('Eating', 'story', SAFE));
check('warning default', layoutText('Warning: disturbing horror graphic descriptions and themes involving violence and death', 'warning', SAFE), true);
check('warning long', layoutText('Warning: this episode contains disturbing graphic horror violence death obsession and disturbing themes of grief and madness tonight', 'warning', SAFE), true);
check('warning with newline', layoutText('Warning: disturbing horror\ngraphic descriptions and violence tonight', 'warning', SAFE), true);
check('warning no prefix', layoutText('contains disturbing graphic horror and themes of violence', 'warning', SAFE), true);
check('huge single word', layoutText('Supercalifragilisticexpialidocious', 'story', SAFE));
check('long real title', layoutText('Gerald the dolphin saved my life then asked for a kidney donation', 'story', SAFE));

// Width overflow guard: longest line must fit
const r = layoutText('Supercalifragilisticexpialidociousandthensomemoreletterstoforcewraphere', 'story', SAFE);
const maxChars = Math.max(...r.lines.map(s => s.length));
const fits = maxChars * 0.46 * r.size <= SAFE + 1;
console.log(fail === 0 && fits ? '\nALL PASS' : '\nFAILURES: ' + (fail + (fits ? 0 : 1)));
if (!fits) console.log(`  width overflow: ${maxChars} chars @ ${r.size}px > ${SAFE}px`);