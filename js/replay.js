(() => {
  'use strict';
  const categories = new Map([
    ['first-try', 'First Try'], ['chaos', 'Stream Chaos'], ['challenges', 'Challenge Runs']
  ]);
  const byId = id => document.getElementById(id);
  const videoId = id => typeof id === 'string' && /^[\w-]{11}$/.test(id);
  const create = (tag, value, className) => {
    const el = document.createElement(tag);
    if (value) el.textContent = value;
    if (className) el.className = className;
    return el;
  };
  const watch = (id, text, shorts = false, cls = 'replay-text') => {
    const a = create('a', text, cls);
    a.href = shorts ? 'https://www.youtube.com/shorts/' + id : 'https://www.youtube.com/watch?v=' + id;
    return a;
  };
  function clipCard(clip) {
    const card = create('article', null, 'replay-card');
    const poster = watch(clip.id, null, true, 'replay-poster');
    poster.setAttribute('aria-label', 'Watch ' + clip.title + ' on YouTube');
    const image = create('img');
    image.alt = '';
    image.loading = 'lazy';
    image.decoding = 'async';
    image.referrerPolicy = 'no-referrer';
    image.addEventListener('error', () => image.remove(), { once: true });
    image.src = 'https://i.ytimg.com/vi/' + clip.id + '/hqdefault.jpg';
    const play = create('span', '▶');
    play.setAttribute('aria-hidden', 'true');
    poster.append(image, play);
    const copy = create('div', null, 'replay-card-copy');
    copy.append(create('p', categories.get(clip.category), 'replay-kicker'),
      create('h3', clip.title), create('p', clip.series, 'replay-muted'));
    if (videoId(clip.sourceId)) copy.append(watch(clip.sourceId, 'Full stream →'));
    card.append(poster, copy);
    return card;
  }
  async function load() {
    try {
      const response = await fetch('data/replay.json', { cache: 'no-cache' });
      if (!response.ok) throw new Error('Replay data unavailable');
      const data = await response.json();
      const featured = data.featured;
      const episodes = [featured, ...(Array.isArray(data.episodes) ? data.episodes : [])]
        .filter(item => item && videoId(item.id) && typeof item.title === 'string');
      const clips = (Array.isArray(data.clips) ? data.clips : []).filter(
        item => item && videoId(item.id) && categories.has(item.category) &&
          typeof item.title === 'string' && typeof item.series === 'string' && typeof item.spoiler === 'boolean'
      );
      const hero = byId('featuredEpisode');
      if (hero && featured && episodes.includes(featured)) {
        const thumb = create('img', null, 'replay-feature-image');
        thumb.alt = '';
        thumb.referrerPolicy = 'no-referrer';
        thumb.addEventListener('error', () => thumb.remove(), { once: true });
        thumb.src = 'https://i.ytimg.com/vi/' + featured.id + '/hqdefault.jpg';
        const badge = create('p', 'WHERE WE LEFT OFF', 'replay-kicker');
        hero.replaceChildren(thumb, badge, create('p', [featured.series, featured.episode].filter(Boolean).join(' / '), 'replay-feature-meta'),
          create('h2', featured.title), create('p', featured.recap, 'replay-muted'), watch(featured.id, 'Watch the full stream →'));
      }
      const home = byId('homeClips');
      if (home) {
        const safe = clips.filter(clip => !clip.spoiler).slice(0, 3);
        home.replaceChildren(...(safe.length ? safe.map(clipCard) : [create('p', 'Browse more moments in the Replay library.', 'replay-muted')]));
      }
      const list = byId('replayEpisodes');
      if (list) {
        list.replaceChildren(...episodes.map(ep => {
          const li = create('li');
          const link = watch(ep.id, null, false, 'replay-episode-link');
          const arrow = create('span', '↗', 'replay-episode-arrow');
          arrow.setAttribute('aria-hidden', 'true');
          link.append(create('span', ep.episode, 'replay-episode-number'), create('strong', ep.title), arrow);
          li.append(link);
          return li;
        }));
        if (!episodes.length) list.replaceWith(create('p', 'No episodes are listed yet.', 'replay-muted'));
      }
      const library = byId('replayClips');
      if (!library) return;
      const search = byId('replaySearch');
      const category = byId('replayCategory');
      const spoilers = byId('replaySpoilers');
      function render() {
        const query = search.value.toLowerCase().trim();
        const matching = clips.filter(clip => (!category.value || category.value === clip.category) &&
          [clip.title, clip.series, categories.get(clip.category)].some(text => text.toLowerCase().includes(query)));
        const visible = spoilers.checked ? matching.filter(clip => !clip.spoiler) : matching;
        const hidden = matching.length - visible.length;
        byId('replayCount').textContent = visible.length + (visible.length === 1 ? ' clip' : ' clips') +
          (hidden ? ' · ' + hidden + ' with outcome spoilers hidden' : '');
        library.replaceChildren(...(visible.length ? visible.map(clipCard) :
          [create('p', hidden ? 'Turn off spoiler hiding to see matching clips.' : 'No matches. Try a different search or category.', 'replay-muted')]));
      }
      byId('replayControls').hidden = false;
      search.addEventListener('input', render);
      category.addEventListener('change', render);
      spoilers.addEventListener('change', render);
      render();
    } catch (error) {
      for (const id of ['homeClips', 'replayClips']) {
        const el = byId(id);
        if (el) el.replaceChildren(create('p', 'Clips are temporarily unavailable here. ', 'replay-muted'));
        if (el) {
          const link = create('a', 'Browse Shorts on YouTube →', 'replay-text');
          link.href = 'https://www.youtube.com/@Swerve256/shorts';
          el.firstElementChild.append(link);
        }
      }
    }
  }
  load();
})();
