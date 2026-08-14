(function(){
  const form = document.getElementById('quickJoinForm');
  const codeInput = document.getElementById('quickRoomCode');
  const msg = document.getElementById('quickJoinMsg');
  const createBtn = document.getElementById('createRoomBtn');
  const accountAction = document.getElementById('accountAction');
  if(accountAction){ accountAction.textContent='Open dashboard'; accountAction.href='/dashboard.html'; }

  codeInput.addEventListener('input', () => {
    codeInput.value = codeInput.value.toUpperCase().replace(/[^A-Z0-9]/g,'').slice(0,6);
    msg.textContent = '';
  });

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const code = codeInput.value.trim().toUpperCase();
    if(code.length !== 6){ msg.textContent = 'Enter the 6-character room code.'; return; }
    msg.textContent = 'Joining room…';
    try{
      const result = await api('/rooms/' + encodeURIComponent(code) + '/request', {method:'POST'});
      if(result.status === 'ACCEPTED') location.href = '/room.html?code=' + encodeURIComponent(code);
      else msg.textContent = result.message || 'Unable to join this room.';
    }catch(err){ msg.textContent = err.message || 'Unable to join this room.'; }
  });

  createBtn.addEventListener('click', async () => {
    const name = prompt('Room name', 'My LiSync Room');
    if(!name || !name.trim()) return;
    createBtn.disabled = true;
    createBtn.classList.add('is-loading');
    try{
      const result = await api('/rooms', {method:'POST', body:JSON.stringify({name:name.trim()})});
      location.href = '/room.html?code=' + encodeURIComponent(result.room.code);
    }catch(err){ msg.textContent = err.message || 'Unable to create the room.'; }
    finally{ createBtn.disabled = false; createBtn.classList.remove('is-loading'); }
  });
})();

(function setupLiSyncLandingEffects(){
  const card = document.querySelector('.ls-command-card');
  if(card && window.matchMedia('(pointer:fine)').matches){
    card.addEventListener('pointermove', (e)=>{
      const r=card.getBoundingClientRect();
      card.style.setProperty('--mx', `${e.clientX-r.left}px`);
      card.style.setProperty('--my', `${e.clientY-r.top}px`);
    });
    card.addEventListener('pointerleave', ()=>{card.style.removeProperty('--mx'); card.style.removeProperty('--my');});
  }
  const input=document.getElementById('quickRoomCode');
  if(input) input.addEventListener('keydown',(e)=>{if(e.key===' ')e.preventDefault();});
})();
