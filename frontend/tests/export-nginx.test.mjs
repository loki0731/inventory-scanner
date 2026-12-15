import assert from 'node:assert/strict';
import { test } from 'node:test';

test('Nginx serves the export page and forwards the JSON attachment', async () => {
  const base = process.env.INVENTORY_TEST_URL ?? 'http://127.0.0.1:3000';
  assert.ok(process.env.API_TOKEN, 'Set API_TOKEN for the running Inventory Scanner');
  const page = await fetch(new URL('/software/export', base));
  assert.equal(page.status, 200);
  assert.match(page.headers.get('server') ?? '', /nginx/i);
  assert.match(await page.text(), /<div id="root">/);

  const download = await fetch(new URL('/api/v1/exports/inventory/download', base), {
    method: 'POST',
    body: '{}',
    headers: {
      Authorization: `Bearer ${process.env.API_TOKEN}`,
      'Content-Type': 'application/json',
    },
  });
  assert.equal(download.status, 200);
  assert.match(download.headers.get('server') ?? '', /nginx/i);
  assert.match(download.headers.get('content-type') ?? '', /^application\/json\b/);
  assert.match(download.headers.get('content-disposition') ?? '', /^attachment; filename="inventory-[a-f0-9-]+\.json"$/);
  const bytes = await download.arrayBuffer();
  assert.equal(bytes.byteLength, Number(download.headers.get('content-length')));
  const file = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
  assert.equal(file.schema_version, '1.0');
  assert.equal(file.source, 'inventory-scanner');
  assert.ok(Array.isArray(file.assets));
});
