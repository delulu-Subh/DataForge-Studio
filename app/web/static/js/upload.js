(() => {
  const form=document.getElementById('upload-form');if(!form)return;
  const input=document.getElementById('dataset-file'),zone=document.getElementById('dropzone');
  const nameBox=document.getElementById('upload-file'),message=document.getElementById('upload-message'),button=document.getElementById('upload-button');
  function setFile(file){if(file){nameBox.hidden=false;nameBox.textContent=`Selected: ${file.name} · ${(file.size/1024/1024).toFixed(2)} MB`;}}
  input.addEventListener('change',()=>setFile(input.files[0]));
  ['dragenter','dragover'].forEach(event=>zone.addEventListener(event,e=>{e.preventDefault();zone.classList.add('dragging');}));
  ['dragleave','drop'].forEach(event=>zone.addEventListener(event,e=>{e.preventDefault();zone.classList.remove('dragging');}));
  zone.addEventListener('drop',e=>{const file=e.dataTransfer.files[0];if(file){input.files=e.dataTransfer.files;setFile(file);}});
  form.addEventListener('submit',async e=>{e.preventDefault();if(!input.files.length)return;button.disabled=true;button.textContent='Uploading and profiling…';message.textContent='Validating file and inspecting its structure.';
    try{const body=new FormData();body.append('file',input.files[0]);const result=await DataForge.request('/api/v1/datasets/upload',{method:'POST',body});DataForge.toast('Dataset uploaded and profiled.','success');window.location.href=result.next_url;}
    catch(error){message.textContent=error.message;message.className='form-message error';button.disabled=false;button.textContent='Upload and profile';}
  });
})();
