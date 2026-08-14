async function initDashboard(){
  const welcome = document.getElementById('welcome');
  if(welcome) welcome.textContent = 'Anonymous listener';
  document.getElementById('createRoom').onsubmit=async e=>{
    e.preventDefault();
    try{
      const x=await api('/rooms',{method:'POST',body:JSON.stringify({name:roomName.value})});
      location.href='/room.html?code='+x.room.code;
    }catch(err){createMsg.textContent=err.message}
  };
  document.getElementById('joinRoom').onsubmit=async e=>{
    e.preventDefault();
    try{
      const code=roomCode.value.trim().toUpperCase();
      const x=await api('/rooms/'+code+'/request',{method:'POST'});
      joinMsg.textContent=x.message;
      if(x.status==='ACCEPTED') location.href='/room.html?code='+code;
    }catch(err){joinMsg.textContent=err.message}
  };
  songFile.onchange=async()=>{
    const f=songFile.files[0]; if(!f)return;
    uploadStatus.textContent='Uploading...';
    const fd=new FormData(); fd.append('file',f);
    try{await api('/songs/upload',{method:'POST',body:fd});uploadStatus.textContent='Uploaded.';songFile.value='';loadSongs()}
    catch(err){uploadStatus.textContent=err.message}
  };
  loadSongs();
}
async function loadSongs(){
  try{
    const songs=await api('/songs');
    const el=document.getElementById('songs');
    el.innerHTML=songs.length?songs.map(s=>`<div class="song"><div>🎵</div><div class="song-info"><div class="song-title">${esc(s.title)}</div><div class="muted">${esc(s.artist||s.filename)}</div></div><button class="btn tiny danger" onclick="deleteSong(${s.id})">Delete</button></div>`).join(''):`<div class="empty">No songs uploaded yet.</div>`;
  }catch(e){}
}
async function deleteSong(id){if(!confirm('Delete this song?'))return;try{await api('/songs/'+id,{method:'DELETE'});loadSongs()}catch(e){alert(e.message)}}

async function syncRoomQueueNavigate(direction){
  if(!['next','previous'].includes(direction)) return;
  const roomCode=window.currentRoomCode||new URLSearchParams(location.search).get('code');
  const res=await fetch(`/api/rooms/${roomCode}/playback/${direction}`,{method:'POST',headers:{'X-LiSync-Guest-ID':guestId()}});
  if(!res.ok) console.error(`Unable to ${direction} track`);
}
