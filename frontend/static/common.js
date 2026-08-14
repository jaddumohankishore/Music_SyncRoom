const API = "/api";

// LiSync is passwordless. Each browser gets a private anonymous identity
// stored locally and sent only as a random guest identifier.
function guestId(){
  let id = localStorage.getItem("lisync_guest_id");
  if(!id){
    id = (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);
    localStorage.setItem("lisync_guest_id", id);
  }
  return id;
}

async function api(path, options={}){
  const headers = {...(options.headers||{})};
  if(!(options.body instanceof FormData) && !headers["Content-Type"]) headers["Content-Type"]="application/json";
  headers["X-LiSync-Guest-ID"] = guestId();
  options.headers = headers;
  const r = await fetch(API+path,options);
  let data={};
  try{data=await r.json()}catch{}
  if(!r.ok) throw new Error(data.detail||"Request failed");
  return data;
}

function esc(s){return String(s??"").replace(/[&<>"']/g,m=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#039;"}[m]));}
function fmt(sec){sec=Math.max(0,Number(sec)||0);const m=Math.floor(sec/60),s=Math.floor(sec%60);return `${m}:${String(s).padStart(2,"0")}`;}
