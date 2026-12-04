async function loadHomeStats() {
  const set = (id, value) => {
    const el = document.getElementById(id);
    if (el) el.textContent = value ?? '—';
  };
  try {
    const response = await fetch('data/stats.json', { cache: 'no-store' });
    if (!response.ok) throw new Error('Stats unavailable');
    const data = await response.json();
    const latest = data.latest_stream || {};
    const stamp = new Date(data.generated_at);
    const formatted = Number.isFinite(stamp.getTime()) ? new Intl.DateTimeFormat('en-US', {
      dateStyle: 'medium', timeStyle: 'short', timeZone: 'America/Chicago'
    }).format(stamp) : '';
    set('homeLatestTitle', latest.title || 'Stream recap');
    set('homeMessages', latest.messages);
    set('homeChatters', latest.unique_chatters);
    set('homeDuration', latest.duration);
    set('homeStatsUpdated', formatted ? 'Last updated ' + formatted + ' CT' : 'Update time unavailable');
    const list = document.getElementById('homeStreakLeaders');
    const leaders = Array.isArray(data.streak_leaders) ? data.streak_leaders.slice(0, 3) : [];
    if (!list || !leaders.length) return;
    list.replaceChildren(...leaders.map((leader, index) => {
      const row = document.createElement('div');
      row.className = 'replay-leader';
      const rank = document.createElement('span');
      rank.textContent = String(index + 1).padStart(2, '0');
      const name = document.createElement('strong');
      name.textContent = leader.username || 'Viewer';
      const streak = document.createElement('span');
      streak.textContent = Number.isFinite(leader.streak) ? leader.streak + (leader.streak === 1 ? ' day' : ' days') : '—';
      row.append(rank, name, streak);
      return row;
    }));
  } catch {
    set('homeStatsUpdated', 'Stats are temporarily unavailable.');
  }
}
loadHomeStats();
