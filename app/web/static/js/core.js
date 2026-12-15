(function(){
  const toastRegion=document.getElementById('toast-region');
  const csrfToken=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const safeMethods=new Set(['GET','HEAD','OPTIONS','TRACE']);
  window.DataForge={
    async request(url,options={}){
      const method=String(options.method||'GET').toUpperCase();
      const headers=new Headers(options.headers||{});
      if(!(options.body instanceof FormData)&&!headers.has('Content-Type')){
        headers.set('Content-Type','application/json');
      }
      if(!safeMethods.has(method)&&csrfToken&&!headers.has('X-CSRFToken')){
        headers.set('X-CSRFToken',csrfToken);
      }
      const response=await fetch(url,{...options,method,headers,credentials:options.credentials||'same-origin'});
      const type=response.headers.get('content-type')||'';
      const payload=type.includes('application/json')?await response.json():await response.text();
      if(!response.ok){const message=payload&&payload.message?payload.message:(payload&&payload.error?payload.error:'Request failed');throw new Error(message);}
      return payload;
    },
    toast(message,type='info'){
      if(!toastRegion)return;
      const el=document.createElement('div');el.className=`toast toast-${type}`;el.textContent=message;toastRegion.appendChild(el);
      window.setTimeout(()=>el.remove(),4500);
    },
    formatNumber(value){return new Intl.NumberFormat().format(value);}
  };
})();
