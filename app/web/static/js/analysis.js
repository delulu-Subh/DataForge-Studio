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
  const runButton=document.getElementById('run-analysis');
  const status=document.getElementById('analysis-status');
  const cancelButton=document.getElementById('cancel-analysis');
  const retryButton=document.getElementById('retry-analysis');
  let activeJobId=null;

  function showRetry(message){
    status.textContent=message;
    status.classList.add('error');
    cancelButton.hidden=true;
    retryButton.hidden=false;
    runButton.disabled=false;
    runButton.textContent='Run analysis and generate report →';
  }

  form.addEventListener('submit',async e=>{
    e.preventDefault();
    runButton.disabled=true;
    retryButton.hidden=true;
    cancelButton.hidden=true;
    status.classList.remove('error');
    runButton.textContent='Starting analysis…';
    status.textContent='Submitting configuration.';
    try{
      const started=await DataForge.request('/api/v1/analysis',{
        method:'POST',
        body:JSON.stringify({dataset_id:datasetId,config:buildConfig()})
      });
      activeJobId=started.job_id;
      cancelButton.hidden=false;
      cancelButton.disabled=false;
      runButton.textContent='Analysis running…';
      status.textContent='Analysis is running. You may cancel it while it is processing.';
      await poll(activeJobId);
    }catch(error){
      if(!retryButton.hidden)return;
      status.textContent=error.message;
      status.classList.add('error');
      cancelButton.hidden=true;
      runButton.disabled=false;
      runButton.textContent='Run analysis and generate report →';
    }
  });

  cancelButton.addEventListener('click',async()=>{
    if(!activeJobId)return;
    cancelButton.disabled=true;
    status.textContent='Requesting cancellation…';
    try{
      const result=await DataForge.request(
        `/api/v1/jobs/${activeJobId}/cancel`,
        {method:'POST'}
      );
      if(result.status==='cancelling'){
        status.textContent='Cancellation requested. DataForge will stop at the next safe processing boundary.';
      }else{
        status.textContent='Analysis cancelled.';
      }
    }catch(error){
      status.textContent=error.message;
      status.classList.add('error');
      cancelButton.disabled=false;
    }
  });

  retryButton.addEventListener('click',async()=>{
    if(!activeJobId)return;
    retryButton.disabled=true;
    status.classList.remove('error');
    status.textContent='Submitting a new job with the saved configuration…';
    try{
      const result=await DataForge.request(
        `/api/v1/jobs/${activeJobId}/retry`,
        {method:'POST'}
      );
      activeJobId=result.job_id;
      retryButton.hidden=true;
      retryButton.disabled=false;
      cancelButton.hidden=false;
      cancelButton.disabled=false;
      runButton.disabled=true;
      runButton.textContent='Analysis running…';
      await poll(activeJobId);
    }catch(error){
      retryButton.disabled=false;
      showRetry(error.message);
    }
  });

  async function poll(jobId){
    while(true){
      const payload=await DataForge.request(`/api/v1/jobs/${jobId}`);
      const job=payload.job;
      if(job.cancel_requested && job.status==='running'){
        status.textContent='Cancellation requested. Finishing the current processing stage…';
      }else{
        status.textContent=`${job.stage.replaceAll('_',' ')} · ${job.progress}%`;
      }
      if(job.status==='completed'&&job.run_id){
        status.textContent='Report generated. Opening report…';
        window.location.href=`/reports/${job.run_id}`;
        return;
      }
      if(['failed','cancelled','timed_out'].includes(job.status)){
        const message=job.error||(
          job.status==='cancelled'?'Analysis cancelled.':
          job.status==='timed_out'?'Analysis reached its execution time limit.':
          'Analysis failed.'
        );
        showRetry(message+' You can retry with the saved configuration.');
        return;
      }
      await new Promise(resolve=>setTimeout(resolve,1200));
    }
  }

})();
