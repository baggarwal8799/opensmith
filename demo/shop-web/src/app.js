// OpenSmith demo shop, browser edition.
//
// This page has no Flagsmith SDK and no server code: it runs in the browser and reads
// every flag through the OpenFeature web SDK and the official OFREP web provider,
// pointed at OpenSmith. The web provider uses OFREP's bulk endpoint, keeps the flags
// in memory and polls with ETag / 304, so a change in Flagsmith shows up on its own.
//
// Settings come from /config.js (written when the container starts):
//   window.OPENSMITH = { url: "http://localhost:8080", clientKey: "...", pollMs: 3000 }

import { OpenFeature, ProviderEvents, ProviderStatus } from '@openfeature/web-sdk';
import { OFREPWebProvider } from '@openfeature/ofrep-web-provider';

const config = window.OPENSMITH ?? {};
const LANGUAGE = 'Browser';

const params = new URLSearchParams(location.search);
// Storage can be blocked (privacy settings, sandboxed iframes); the shop must still work.
function storage(action) {
  try {
    return action(window.localStorage);
  } catch {
    return null;
  }
}
const stored = storage((s) => s.getItem('shop_user'));
const user = params.get('user') || stored || `visitor-${Math.random().toString(36).slice(2, 10)}`;
const country = params.get('country') ?? '';
storage((s) => s.setItem('shop_user', user));
let lastMessage = '';

// The accent goes inside a <style> block, where HTML escaping does not help: accept only a hex colour.
const safeColor = (value) => (/^#[0-9a-fA-F]{3,8}$/.test(String(value)) ? value : '#111827');

const escape = (text) =>
  String(text).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

// The browser has one user, so the context is set once (OpenFeature's "static context").
await OpenFeature.setContext({ targetingKey: user, country });
const flags = OpenFeature.getClient('shop-web');
const template = await (await fetch('page.html')).text();

// Connect to OpenSmith. If it is unreachable or still loading (503), the page shows the code
// defaults and keeps retrying; it fills in the real values as soon as OpenSmith answers.
async function connect() {
  try {
    await OpenFeature.setProviderAndWait(
      new OFREPWebProvider({
        baseUrl: config.url,
        headers: [['Authorization', `Bearer ${config.clientKey}`]],
        pollInterval: config.pollMs ?? 3000,
      }),
    );
    render();
  } catch {
    setTimeout(connect, 5000);
  }
}

// Read every flag the shop uses. Each call is a standard OpenFeature call with a code default.
function readFlags() {
  const cta = flags.getStringDetails('checkout_cta', 'blue');
  return {
    checkoutCta: cta.value,
    variant: cta.variant ?? null,
    inExperiment: Boolean(cta.flagMetadata?.inExperiment),
    freeShipping: flags.getBooleanValue('free_shipping_banner', false),
    discountPercent: flags.getNumberValue('discount_percent', 0),
    ui: flags.getObjectValue('ui_config', { accent: '#111827', showReviews: false, maxItems: 4 }),
    notice: flags.getStringValue('maintenance_notice', ''),
  };
}

// OFREP has no tracking endpoint, so conversions go to OpenSmith's small /track extension.
async function trackPurchase() {
  try {
    const response = await fetch(`${config.url}/opensmith/v1/track`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${config.clientKey}` },
      body: JSON.stringify({ event: 'purchase', targetingKey: user, value: 49 }),
      signal: AbortSignal.timeout(5000),
    });
    return response.status === 202;
  } catch {
    return false;
  }
}

function render(message = lastMessage) {
  lastMessage = message; // a flag change re-renders the page but keeps the purchase message
  const f = readFlags();
  const price = 49;
  // Whole cents, half-cent rounded up, the same formula in every shop
  // (toFixed and Python/Go "%.2f" round an exact half differently).
  const off = Math.min(100, Math.max(0, f.discountPercent)); // a discount outside 0-100% from remote config is clamped
  const cents = Math.floor((price * 100 * (100 - off)) / 100 + 0.5);
  const final = `${Math.floor(cents / 100)}.${String(cents % 100).padStart(2, '0')}`;
  const values = {
    LANGUAGE,
    ACCENT: safeColor(f.ui.accent),
    BUTTON: f.checkoutCta === 'green' ? '#16a34a' : '#2563eb',
    BANNER: f.freeShipping ? '<div class="banner">Free shipping on every order today</div>' : '',
    NOTICE: f.notice ? `<div class="notice">${escape(f.notice)}</div>` : '',
    PRICE: `$${final}`,
    WAS: f.discountPercent ? `<span class="was">$${price.toFixed(2)}</span>` : '',
    DISCOUNT_LINE: f.discountPercent ? `<div>${f.discountPercent}% off for you</div>` : '',
    BUY_ACTION: '#',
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
  const html = template.replace(/{{([A-Z_]+)}}/g, (_, name) => values[name] ?? '');
  const page = new DOMParser().parseFromString(html, 'text/html');
  document.title = page.title;
  document.head.querySelectorAll('style[data-shop]').forEach((node) => node.remove());
  for (const style of page.head.querySelectorAll('style')) {
    style.dataset.shop = '1';
    document.head.append(style);
  }
  document.body.replaceChildren(...page.body.childNodes);
  // For automated checks: the values, and whether they come from OpenSmith yet (not code defaults).
  document.body.dataset.flags = JSON.stringify(f);
  document.body.dataset.ready = String(flags.providerStatus === ProviderStatus.READY);
  document.querySelector('form').addEventListener('submit', async (event) => {
    event.preventDefault();
    render((await trackPurchase()) ? 'Thanks! Your purchase was recorded for the experiment.' : 'Not recorded');
  });
}

render(); // code defaults until OpenSmith answers
connect();
// The web provider polls OpenSmith; when Flagsmith changes, re-render with the new values.
OpenFeature.addHandler(ProviderEvents.ConfigurationChanged, () => render());
