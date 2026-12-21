/**
 * BâtiSwift Laz — marque et chargements officiels.
 * Sources réutilisées :
 * - BatiSwift/assets/logo.svg (symbole vectoriel officiel)
 * - BatiSwift/loading-references/apercu-laz.html
 * - BatiSwift/loading-references/apercu chargement changement de page.html
 */

const LOGO_URL = '/assets/batiswift-logo.svg';
const ARROW_VIEW_BOX = '277.1 29.3 440.2 440.2';
const ARROW_PATH = 'M393.167664,222.135361 C395.836517,216.346741 398.299530,210.879730 400.886688,205.472107 C402.713867,201.652969 401.828064,199.600952 397.687042,197.932022 C371.438080,187.353119 345.283661,176.539017 319.130066,165.725204 C317.242554,164.944763 315.608429,163.551605 313.856476,162.443344 C313.844757,161.916824 313.833008,161.390289 313.821289,160.863770 C317.229431,159.551041 320.562012,157.976562 324.057678,156.966873 C352.697083,148.694702 381.322418,140.368225 410.038605,132.368973 C446.290100,122.270676 482.635071,112.508537 518.916992,102.518913 C545.072021,95.317589 571.193542,87.994682 597.321899,80.696877 C604.207703,78.773628 611.004883,76.496323 617.952576,74.843231 C622.967957,73.649902 623.989197,75.065216 622.519165,80.126289 C611.607910,117.691093 600.536133,155.210022 589.808777,192.827225 C579.903259,227.562531 570.469543,262.432159 560.628113,297.186035 C552.963867,324.251465 545.015015,351.236572 537.094116,378.228424 C536.680847,379.636414 535.343628,380.773224 534.436646,382.036316 C533.194336,380.848877 531.400269,379.889954 530.798584,378.437195 C526.595764,368.289734 522.621338,358.047333 518.609131,347.821472 C512.529846,332.327362 506.569031,316.785889 500.366760,301.341309 C498.244965,296.057739 496.229919,295.575500 491.793060,299.283600 C487.721344,302.686523 484.038361,306.560974 480.245728,310.290283 C457.331512,332.821869 434.296814,355.233307 411.585815,377.968109 C398.506958,391.060669 386.558197,405.158081 376.635284,420.885620 C375.511597,422.666687 373.239960,423.723511 371.500641,425.116180 C370.167511,423.183594 367.908875,421.366638 367.650604,419.299713 C365.897430,405.269684 363.767761,391.215027 363.271515,377.115112 C362.350586,350.946106 363.755157,324.846710 368.990814,299.066650 C374.345795,272.698822 382.487366,247.220078 393.167664,222.135361 z';

const WORD = {
  viewBox: '-8 -8 322 118',
  strokes: [
    { d: 'M2 0H26', len: 24.0 },
    { d: 'M14 0V100H66V84', len: 168.0 },
    { d: 'M150 0L112 100', len: 107.0 },
    { d: 'M150 0L188 100', len: 107.0 },
    { d: 'M128 66H172', len: 44.0 },
    { d: 'M100 100H124M176 100H200', len: 48.0 },
    { d: 'M232 14V0H302L232 100H302V86', len: 290.1 },
  ],
};

let officialLogoPromise = null;
let currentWelcome = null;

function seen(key, write) {
  try {
    if (write) sessionStorage.setItem(key, '1');
    return sessionStorage.getItem(key) === '1';
  } catch {
    return false;
  }
}

function getOfficialLogo() {
  if (!officialLogoPromise) {
    officialLogoPromise = fetch(LOGO_URL, { cache: 'force-cache' })
      .then((response) => {
        if (!response.ok) throw new Error(`Logo HTTP ${response.status}`);
        return response.text();
      })
      .then((source) => {
        const doc = new DOMParser().parseFromString(source, 'image/svg+xml');
        const paths = [...doc.querySelectorAll('path')];
        if (paths.length < 2) throw new Error('Tracés du logo officiel incomplets');
        const part = (path, fallback) => [[path.getAttribute('d'), path.getAttribute('fill') || fallback]];
        return {
          viewBox: doc.documentElement.getAttribute('viewBox') || '0 0 693 701',
          base: part(paths[0], '#2C1B37'),
          arrow: part(paths[1], '#2C1B38'),
        };
      })
      .catch((error) => {
        officialLogoPromise = null;
        console.warn('[BatiSwiftLaz] Logo officiel indisponible :', error);
        return null;
      });
  }
  return officialLogoPromise;
}

export function playWelcome(options = {}) {
  const reducedByPreference = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const o = Object.assign({
    duration: 2900,
    force: false,
    once: true,
    storageKey: 'batiswift:welcome:laz',
    reducedMotion: reducedByPreference,
  }, options);
  if (currentWelcome) return currentWelcome.done;

  const off = document.documentElement.dataset.lzw === 'off' || /[?&]intro=off\b/.test(location.search);
  if (!o.force && (off || (o.once && seen(o.storageKey)))) return Promise.resolve('skipped');

  let element = null;
  let timer = null;
  let observer = null;
  const locked = [];
  const savedOverflow = [];
  let lastFocus = document.activeElement;
  let finish;
  const done = new Promise((resolve) => { finish = resolve; });

  const close = (reason) => {
    if (!currentWelcome) return;
    currentWelcome = null;
    clearTimeout(timer);
    document.removeEventListener('keydown', onKey);
    try {
      if (observer) observer.disconnect();
      locked.forEach((node) => { node.inert = false; });
      savedOverflow.forEach(([node, value, priority]) => node.style.setProperty('overflow', value, priority));
      if (element) element.remove();
      if (lastFocus && lastFocus !== document.body && lastFocus.isConnected) lastFocus.focus({ preventScroll: true });
    } catch (error) {
      console.warn('[BatiSwiftLaz]', error);
      if (element) element.remove();
    }
    finish(reason || 'skipped');
  };
  currentWelcome = { done, close };

  function onKey(event) {
    if (event.key === 'Escape') close();
  }

  getOfficialLogo().then((logo) => {
    if (!logo || !currentWelcome) {
      if (!logo) close('error');
      return;
    }
    const k = o.duration / 2900;
    let cursor = 0;
    let pass1 = '';
    let pass2 = '';
    WORD.strokes.forEach((stroke) => {
      const duration = Math.max(140, stroke.len * 0.95) * k;
      const path = (extraClass, extraDelay) => `<path class="lzw-p${extraClass}" pathLength="1" d="${stroke.d}" style="--d:${duration}ms;--t:${cursor + extraDelay}ms"/>`;
      pass1 += path('', 0);
      pass2 += path(' lzw-p2', 70 * k);
      cursor += duration + 80 * k;
    });
    const wordDelay = 2670 * k;
    const fadeDelay = wordDelay + cursor + 650 * k;
    const total = fadeDelay + 350 * k;
    const part = (name) => `<g class="lzw-${name}">${logo[name].map((path) => `<path d="${path[0]}" fill="${path[1]}"/>`).join('')}</g>`;

    element = document.createElement('div');
    element.className = `lzw${o.reducedMotion ? ' lzw-reduced' : ''}`;
    element.style.setProperty('--lzw-logo', 'min(46vmin, 260px)');
    if (!o.reducedMotion) {
      [['duration', o.duration], ['fade-delay', fadeDelay], ['fade', 350 * k], ['word-delay', wordDelay]]
        .forEach(([name, value]) => element.style.setProperty(`--lzw-${name}`, `${value}ms`));
    }
    element.innerHTML = `<svg class="lzw-logo" viewBox="${logo.viewBox}" role="img" aria-label="BâtiSwift Laz">${part('base')}${part('arrow')}</svg>
      <svg class="lzw-word" viewBox="${WORD.viewBox}" aria-hidden="true">
        <defs><filter id="lzw-pencil" filterUnits="userSpaceOnUse" x="-20" y="-20" width="360" height="160">
          <feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="2" seed="7" result="n"/>
          <feDisplacementMap in="SourceGraphic" in2="n" scale="1.1" xChannelSelector="R" yChannelSelector="G" result="d"/>
          <feColorMatrix in="n" type="matrix" values="0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 1.8 0 0 0 .02" result="g"/>
          <feComposite in="d" in2="g" operator="in"/>
        </filter></defs><g filter="url(#lzw-pencil)">${pass2}${pass1}</g>
      </svg>`;
    element.tabIndex = -1;
    element.addEventListener('animationend', (event) => {
      if (event.target === element) close('completed');
    });
    document.body.appendChild(element);

    const lock = () => {
      Array.prototype.forEach.call(document.body.children, (node) => {
        if (node !== element && !node.inert && node.tagName !== 'SCRIPT') {
          node.inert = true;
          locked.push(node);
        }
      });
    };
    lock();
    observer = new MutationObserver(lock);
    observer.observe(document.body, { childList: true });
    [document.documentElement, document.body].forEach((node) => {
      savedOverflow.push([node, node.style.getPropertyValue('overflow'), node.style.getPropertyPriority('overflow')]);
      node.style.setProperty('overflow', 'hidden', 'important');
    });
    ['wheel', 'touchmove'].forEach((type) => element.addEventListener(type, (event) => event.preventDefault(), { passive: false }));
    element.focus({ preventScroll: true });
    document.addEventListener('keydown', onKey);
    timer = setTimeout(() => close('timeout'), (o.reducedMotion ? 900 : total) + 600);
    seen(o.storageKey, true);
  });

  return done;
}

export function skipWelcome() {
  if (currentWelcome) currentWelcome.close();
}

// Indicateur de navigation : mêmes comportements que la référence BâtiSwift.
const pageTokens = new Set();
const localTokens = new Map();
let pageCount = 0;
let pageIndicator = null;
let lockedPages = [];
let lastPageFocus = null;

export function loaderIcon() {
  const span = document.createElement('span');
  span.className = 'bsl-arrow';
  span.setAttribute('aria-hidden', 'true');
  span.innerHTML = `<svg viewBox="${ARROW_VIEW_BOX}" focusable="false"><path fill="currentColor" d="${ARROW_PATH}"/></svg>`;
  return span;
}

function buildIndicator(kind, label) {
  const element = document.createElement('div');
  const text = document.createElement('span');
  element.className = `bsl bsl-${kind}`;
  element.setAttribute('role', 'status');
  text.className = 'bsl-text';
  element.append(loaderIcon(), text);
  setTimeout(() => { text.textContent = label; }, 30);
  return element;
}

function indicator(host, kind, options) {
  let element = null;
  let shownAt = 0;
  const wait = setTimeout(() => {
    element = buildIndicator(kind, options.label);
    shownAt = Date.now();
    host.appendChild(element);
    if (kind === 'page') lockPage(element);
  }, options.delay);
  return (now) => {
    clearTimeout(wait);
    if (!element) return;
    const node = element;
    element = null;
    setTimeout(() => {
      if (kind === 'page') unlockPage();
      node.classList.add('bsl-out');
      setTimeout(() => node.remove(), 180);
    }, now ? 0 : Math.max(0, options.min - (Date.now() - shownAt)));
  };
}

function lockPage(element) {
  lastPageFocus = document.activeElement;
  Array.prototype.forEach.call(document.body.children, (node) => {
    if (node !== element && !node.inert && node.tagName !== 'SCRIPT') {
      node.inert = true;
      lockedPages.push(node);
    }
  });
}

function unlockPage() {
  lockedPages.forEach((node) => { node.inert = false; });
  lockedPages = [];
  if (lastPageFocus && lastPageFocus.isConnected && document.activeElement === document.body) lastPageFocus.focus();
}

function loaderOptions(options) {
  return Object.assign({ label: 'Chargement en cours', delay: 150, min: 300, timeout: 15000 }, options);
}

function token(options, release) {
  let open = true;
  const timer = setTimeout(() => { hide(); options.onTimeout?.(); }, options.timeout);
  function hide(now) {
    if (!open) return;
    open = false;
    clearTimeout(timer);
    release(now);
  }
  return { hide: () => hide(false), abort: () => hide(true) };
}

function track(handle) {
  pageTokens.add(handle);
  return handle;
}

function show(options = {}) {
  if (currentWelcome) return { hide() {}, abort() {} };
  const o = loaderOptions(options);
  if (!pageCount++) pageIndicator = indicator(document.body, 'page', o);
  const handle = track(token(o, (now) => {
    pageTokens.delete(handle);
    if (!--pageCount) {
      pageIndicator?.(now);
      pageIndicator = null;
    }
  }));
  return handle;
}

function local(target, options = {}) {
  const host = typeof target === 'string' ? document.querySelector(target) : target;
  if (!host) return { hide() {}, abort() {} };
  const o = loaderOptions(options);
  let state = localTokens.get(host);
  if (!state) {
    state = {
      count: 0,
      busy: host.getAttribute('aria-busy'),
      positioned: getComputedStyle(host).position === 'static',
    };
    if (state.positioned) host.classList.add('bsl-host');
    host.setAttribute('aria-busy', 'true');
    state.close = indicator(host, 'local', o);
    localTokens.set(host, state);
  }
  state.count++;
  const handle = track(token(o, (now) => {
    pageTokens.delete(handle);
    if (--state.count) return;
    state.close(now);
    localTokens.delete(host);
    if (state.busy === null) host.removeAttribute('aria-busy');
    else host.setAttribute('aria-busy', state.busy);
    if (state.positioned) setTimeout(() => {
      if (!localTokens.has(host)) host.classList.remove('bsl-host');
    }, o.min + 200);
  }));
  return handle;
}

function wrap(task, options = {}) {
  const handle = options.target ? local(options.target, options) : show(options);
  return new Promise((resolve) => { resolve(typeof task === 'function' ? task() : task); }).finally(handle.hide);
}

function reset() {
  Array.from(pageTokens).forEach((handle) => handle.abort());
}

window.addEventListener('pageshow', (event) => { if (event.persisted) reset(); });

export const loader = { show, local, wrap, reset, icon: loaderIcon };
