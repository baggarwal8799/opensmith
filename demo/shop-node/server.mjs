// OpenSmith demo shop, Node.js edition.
//
// This app has no Flagsmith SDK. It reads every flag through the OpenFeature
// server SDK and the official OFREP provider, pointed at OpenSmith.
//
//   GET  /?user=<id>&country=<cc>   the shop page
//   GET  /api/flags?user=&country=  the evaluated flags as JSON (used by the traffic script)
//   POST /buy?user=<id>             records a "purchase" conversion through OpenSmith
//   GET  /health                    liveness

import http from 'node:http';
import { readFileSync } from 'node:fs';
import { OpenFeature } from '@openfeature/server-sdk';
import { OFREPProvider } from '@openfeature/ofrep-provider';

const OPENSMITH_URL = process.env.OPENSMITH_URL ?? 'http://localhost:8080';
const CLIENT_KEY = process.env.FLAGSMITH_CLIENT_KEY ?? '';
const PORT = Number(process.env.PORT ?? 3001);
const LANGUAGE = 'Node.js';

// The page template is shared by every server shop (demo/shared/page.html), so they look the same.
const TEMPLATE = readFileSync(process.env.PAGE_TEMPLATE ?? new URL('../shared/page.html', import.meta.url), 'utf8');

// Point OpenFeature at OpenSmith. The Flagsmith client-side key goes in the standard Bearer header.
await OpenFeature.setProviderAndWait(
  // A short timeout: if OpenSmith is down, the page should fall back to code defaults quickly.
  new OFREPProvider({ baseUrl: OPENSMITH_URL, headers: [['Authorization', `Bearer ${CLIENT_KEY}`]], timeoutMs: 2000 }),
);
const flags = OpenFeature.getClient('shop-node');

// Read every flag the shop uses. Each call is a standard OpenFeature call with a code default.
async function readFlags(user, country) {
  const context = { targetingKey: user, country };
  // All six in parallel, so a slow or unreachable OpenSmith costs one timeout, not six.
  const [cta, freeShipping, discountPercent, ui, notice, legacySearch] = await Promise.all([
    flags.getStringDetails('checkout_cta', 'blue', context),
    flags.getBooleanValue('free_shipping_banner', false, context),
    flags.getNumberValue('discount_percent', 0, context),
    flags.getObjectValue('ui_config', { accent: '#111827', showReviews: false, maxItems: 4 }, context),
    flags.getStringValue('maintenance_notice', '', context),
    flags.getBooleanValue('legacy_search', false, context),
  ]);
  return {
    checkoutCta: cta.value,
    variant: cta.variant ?? null,
    inExperiment: Boolean(cta.flagMetadata?.inExperiment),
    freeShipping,
    discountPercent,
    ui,
    notice,
    legacySearch,
  };
}

// OFREP has no tracking endpoint, so conversions go to OpenSmith's small /track extension.
async function trackPurchase(user, amount) {
  try {
    const response = await fetch(`${OPENSMITH_URL}/opensmith/v1/track`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${CLIENT_KEY}` },
      body: JSON.stringify({ event: 'purchase', targetingKey: user, value: amount }),
      signal: AbortSignal.timeout(2000),
    });
    return response.status === 202;
  } catch {
    return false; // OpenSmith unreachable or restarting: the page says "Not recorded"
  }
}

function decodeCookie(value) {
  try {
    return decodeURIComponent(value);
  } catch {
    return ''; // a malformed cookie: treat the visitor as new
  }
}

// The accent goes inside a <style> block, where HTML escaping does not help: accept only a hex colour.
const safeColor = (value) => (/^#[0-9a-fA-F]{3,8}$/.test(String(value)) ? value : '#111827');

const escape = (text) =>
  String(text).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

function page(user, country, f, message = '') {
  const price = 49;
  // Whole cents, half-cent rounded up, the same formula in every shop
  // (toFixed and Python/Go "%.2f" round an exact half differently).
  const off = Math.min(100, Math.max(0, f.discountPercent)); // a discount outside 0-100% from remote config is clamped
  const cents = Math.floor((price * 100 * (100 - off)) / 100 + 0.5);
  const final = `${Math.floor(cents / 100)}.${String(cents % 100).padStart(2, '0')}`;
  const query = `user=${encodeURIComponent(user)}&country=${encodeURIComponent(country)}`;
  const values = {
    LANGUAGE,
    ACCENT: safeColor(f.ui.accent),
    BUTTON: f.checkoutCta === 'green' ? '#16a34a' : '#2563eb',
    BANNER: f.freeShipping ? '<div class="banner">Free shipping on every order today</div>' : '',
    NOTICE: f.notice ? `<div class="notice">${escape(f.notice)}</div>` : '',
    PRICE: `$${final}`,
    WAS: f.discountPercent ? `<span class="was">$${price.toFixed(2)}</span>` : '',
    DISCOUNT_LINE: f.discountPercent ? `<div>${f.discountPercent}% off for you</div>` : '',
    BUY_ACTION: `/buy?${query}`,
    MESSAGE: message ? `<div class="msg">${escape(message)}</div>` : '',
    USER: escape(user),
    COUNTRY: escape(country || '-'),
    CTA: escape(f.checkoutCta),
    VARIANT: escape(f.variant ?? '-'),
    IN_EXPERIMENT: f.inExperiment ? ', in experiment' : '',
    FREE_SHIPPING: String(f.freeShipping),
    DISCOUNT: String(f.discountPercent),
    // Only the field the shop uses, so every language shows the same text (no JSON serializer differences).
    UI: `accent ${safeColor(f.ui.accent)}`,
    NOTICE_VALUE: escape(f.notice || '(code default: empty)'),
  };
  return TEMPLATE.replace(/{{([A-Z_]+)}}/g, (_, name) => values[name] ?? '');
}

function visitor(url, req) {
  const cookie = /(?:^|;\s*)shop_user=([^;]+)/.exec(req.headers.cookie ?? '')?.[1];
  const user = url.searchParams.get('user') || (cookie && decodeCookie(cookie)) || `visitor-${Math.random().toString(36).slice(2, 10)}`;
  return { user, country: url.searchParams.get('country') ?? '' };
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url ?? '/', 'http://localhost');
  try {
    if (url.pathname === '/health') {
      res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ status: 'ok', language: LANGUAGE }));
      return;
    }
    const { user, country } = visitor(url, req);
    const cookie = `shop_user=${encodeURIComponent(user)}; Path=/; SameSite=Lax`;
    if (url.pathname === '/api/flags') {
      const body = JSON.stringify({ language: LANGUAGE, user, ...(await readFlags(user, country)) });
      res.writeHead(200, { 'Content-Type': 'application/json' }).end(body);
      return;
    }
    if (url.pathname === '/buy' && req.method === 'POST') {
      const tracked = await trackPurchase(user, 49);
      const message = tracked ? 'Thanks! Your purchase was recorded for the experiment.' : 'Not recorded';
      const html = page(user, country, await readFlags(user, country), message); // build before writeHead
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Set-Cookie': cookie }).end(html);
      return;
    }
    if (url.pathname === '/') {
      const html = page(user, country, await readFlags(user, country)); // build before writeHead
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Set-Cookie': cookie }).end(html);
      return;
    }
    res.writeHead(404).end('Not found');
  } catch (error) {
    console.error(error);
    if (!res.headersSent) res.writeHead(500);
    res.end('Error');
  }
});

server.listen(PORT, () => console.log(`shop-node on :${PORT}, flags from ${OPENSMITH_URL}`));
