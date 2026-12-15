(() => {
  const form=document.getElementById('analysis-form');if(!form)return;
  const datasetId=window.DATAFORGE_DATASET_ID;let filters=[],customMetrics=[];
  const filterList=document.getElementById('filter-list'),metricList=document.getElementById('custom-metric-list');
  function renderChips(){filterList.innerHTML='';filters.forEach((f,i)=>{const chip=document.createElement('span');chip.className='chip';chip.textContent=`${f.column} ${f.operator} ${f.value??''}`;const b=document.createElement('button');b.type='button';b.textContent='×';b.setAttribute('aria-label',`Remove filter ${f.column} ${f.operator}`);b.addEventListener('click',()=>{filters.splice(i,1);renderChips();});chip.appendChild(b);filterList.appendChild(chip);});metricList.innerHTML='';customMetrics.forEach((m,i)=>{const chip=document.createElement('span');chip.className='chip';chip.textContent=`${m.name} = ${m.formula}`;const b=document.createElement('button');b.type='button';b.textContent='×';b.setAttribute('aria-label',`Remove calculated metric ${m.name}`);b.addEventListener('click',()=>{customMetrics.splice(i,1);renderChips();});chip.appendChild(b);metricList.appendChild(chip);});}
  document.getElementById('add-filter').addEventListener('click',()=>{const column=document.getElementById('filter-column').value,operator=document.getElementById('filter-operator').value,value=document.getElementById('filter-value').value;if(!column){DataForge.toast('Choose a filter column first.','error');return;}if(!['is_null','not_null'].includes(operator)&&!value){DataForge.toast('Enter a filter value.','error');return;}const parsedValue=operator==='in'||operator==='between'?value.split(',').map(v=>v.trim()):value;filters.push({column,operator,value:parsedValue});document.getElementById('filter-value').value='';renderChips();});
  document.getElementById('add-custom-metric').addEventListener('click',()=>{const name=document.getElementById('custom-name').value.trim(),formula=document.getElementById('custom-formula').value.trim();if(!name||!formula){DataForge.toast('Enter a metric name and formula.','error');return;}customMetrics.push({name,formula});document.getElementById('custom-name').value='';document.getElementById('custom-formula').value='';renderChips();});
  document.getElementById('select-all-columns').addEventListener('click',()=>{document.querySelectorAll('input[name="column"]').forEach(el=>{if(el.dataset.role!=='identifier')el.checked=true;});});
  function selectedValues(name){return [...document.querySelectorAll(`input[name="${name}"]:checked`)].map(el=>el.value);}
  function buildConfig(){const selected={numeric:[],categorical:[],datetime:[],identifier:[],text:[],ignored:[]};document.querySelectorAll('input[name="column"]').forEach(el=>{const role=el.closest('.column-role-card').querySelector('.role-override').value;if(el.checked&&role!=='ignored'){selected[role].push(el.value);}else selected.ignored.push(el.value);});return {analysis_mode:form.querySelector('input[name="analysis_mode"]:checked').value,selected_columns:selected,analysis_modules:Object.fromEntries(selectedValues('module').map(v=>[v,true])),metrics:[...document.getElementById('metrics').selectedOptions].map(o=>o.value),group_by:[...document.getElementById('group-by').selectedOptions].map(o=>o.value),filters,custom_metrics:customMetrics,charts:selectedValues('chart'),report_sections:selectedValues('report_section'),question:document.getElementById('analysis-question').value,date_granularity:document.getElementById('date-granularity').value};}
  form.addEventListener('submit',async e=>{e.preventDefault();const button=document.getElementById('run-analysis'),status=document.getElementById('analysis-status');button.disabled=true;button.textContent='Starting analysis…';status.textContent='Submitting configuration.';
    try{const started=await DataForge.request('/api/v1/analysis',{method:'POST',body:JSON.stringify({dataset_id:datasetId,config:buildConfig()})});status.textContent='Analysis is running. Keep this page open while the report is generated.';await poll(started.job_id,status);}
    catch(error){status.textContent=error.message;status.classList.add('error');button.disabled=false;button.textContent='Run analysis and generate report →';}
  });
  async function poll(jobId,status){
    while(true){
      const payload=await DataForge.request(`/api/v1/jobs/${jobId}`),job=payload.job;
      status.textContent=`${job.stage.replaceAll('_',' ')} · ${job.progress}%`;
      if(job.status==='completed'&&job.run_id){status.textContent='Report generated. Opening report…';window.location.href=`/reports/${job.run_id}`;return;}
      if(job.status==='failed'){throw new Error(job.error||'Analysis failed.');}
      await new Promise(resolve=>setTimeout(resolve,1200));
    }
  }

})();
