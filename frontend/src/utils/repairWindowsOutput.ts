// Reinterpret only bytes that represent Russian letters in the OEM code page.
const ansi = new TextDecoder('windows-1251');
const oem = new TextDecoder('ibm866');
const letters = new Map<string, string>();
for (let byte = 128; byte <= 255; byte++) {
  const bytes = Uint8Array.of(byte);
  const letter = oem.decode(bytes);
  if (/[А-Яа-яЁё]/.test(letter)) letters.set(ansi.decode(bytes), letter);
}

// Require several unusual characters together before changing a line.
const fragment = new RegExp(`[${Array.from(letters.keys()).join('')}]{3,}`, 'g');

export function repairWindowsOutput(text: string): string {
  return text.replace(/[^\r\n]+/g, (line) => {
    const corrupted = line.match(fragment)?.some((word) =>
      (word.match(/[^А-Яа-яЁё]/g)?.length ?? 0) >= 2
    );
    if (!corrupted) return line;
    return line.replace(/[^\x00-\x7f]+/g, (word) => {
      if (/[А-Яр-я]/.test(word)) return word;
      return Array.from(word, (char) => letters.get(char) ?? char).join('');
    });
  });
}
