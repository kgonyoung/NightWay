const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname,'../scripts/web_app.py'),'utf8');
const script = source.match(/<script>([\s\S]*?)<\/script>/)[1];
let checks=0;
function check(value,label){assert.ok(value,label);checks+=1;}
const tick=()=>new Promise(resolve=>setImmediate(resolve));

function world(){
  class Element{
    constructor(){this.events={};this.attributes={};this.dataset={};this.value='';this.disabled=false;this.children=[];this._html='';this._text='';}
    set innerHTML(value){
      this._html=value;this._text='';this.children=[];
      const decode=s=>s.replaceAll('&quot;','"').replaceAll('&#039;',"'").replaceAll('&lt;','<').replaceAll('&gt;','>').replaceAll('&amp;','&');
      for(const match of value.matchAll(/<button type="button" class="node" data-id="([^"]*)" data-name="([^"]*)">/g)){
        const child=new Element();child.dataset={id:decode(match[1]),name:decode(match[2])};this.children.push(child);
      }
    }
    get innerHTML(){return this._html;}
    set textContent(value){this._text=value;this._html='';this.children=[];}
    get textContent(){return this._text;}
    addEventListener(type,callback){this.events[type]=callback;}
    setAttribute(name,value){this.attributes[name]=value;}
    querySelectorAll(){return this.children;}
    focus(){this.focused=true;}
    scrollIntoView(){}
    appendChild(child){this.children.push(child);if(child.id)elements.set(child.id,child);}
  }
  const elements=new Map(),timers=new Map(),requests=[],storage=new Map();
  const el=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
  let sequence=0;
  const document={getElementById:el,createElement:()=>new Element()};
  const localStorage={
    getItem:key=>storage.has(key)?storage.get(key):null,
    setItem:(key,value)=>storage.set(key,String(value))
  };
  const context=vm.createContext({document,AbortController,
    localStorage,
    setTimeout:callback=>{const id=++sequence;timers.set(id,callback);return id;},
    clearTimeout:id=>timers.delete(id),
    fetch:(url,options={})=>new Promise((resolve,reject)=>requests.push({url,options,resolve,reject}))
  });
  new vm.Script(script,{filename:'nightway-inline-ui.js'}).runInContext(context);
  el('maxWalk').value='30';el('mapBtn').disabled=true;
  return {el,context,requests,storage,
    input(id,value){el(id).value=value;el(id).events.input({target:el(id)});},
    runTimers(){const ready=[...timers.values()];timers.clear();ready.forEach(callback=>callback());},
    reply(i,data,ok=true,status=200){requests[i].resolve({ok,status,json:async()=>data,text:async()=>JSON.stringify(data)});},
    pick(target,index=0){el(target+'Results').children[index].events.click();},
    state(){return vm.runInContext('state',context);},
    click(id){return el(id).events.click();},
    submit(){return el('routeForm').events.submit({preventDefault(){}});}
  };
}

async function main(){
  check(source.includes('id="startSearch" value=""') && source.includes('id="endSearch" value=""'),'official stops start unselected');
  check(!source.includes('id="presentationBtn"') && !source.includes('id="scheduleDemo"') && !source.includes('id="refreshBikeBtn"'),'demo controls absent');
  {
    const w=world();
    vm.runInContext('updateRouteButton()',w.context);
    check(w.state().start===null && w.state().end===null && w.el('routeBtn').disabled,'route disabled before selections');
    const pending=vm.runInContext('loadDataStatus()',w.context);
    check(w.requests[0].url==='/api/data/status','status endpoint used');
    w.reply(0,{ok:true,data:{backend:{state:'ready',kind:'wsl'},bus:{routes:14,stops:2100,model:'official-route-stops',sourceDate:'2026-11-02',sourceAgeDays:28,serviceWindows:{state:'ready',routes:14,sourceUpdatedAt:'2026-03-20'}}}});
    await pending;
    check(w.el('busCoverage').textContent.includes('14개 노선') && w.el('busCoverage').textContent.includes('2,100개'),'official coverage rendered');
    check(w.el('backendStatus').textContent.includes('WSL') && w.state().backendReady,'routing backend readiness rendered');
    check(w.el('busSourceDate').textContent==='2026-11-02 · 28일 경과','official source age rendered');
    check(w.el('dataStatusMessage').textContent.includes('실시간 도착 조회는 API 키 설정 후'),'optional live-arrival state rendered');
    vm.runInContext('state.start={id:"s"};state.end={id:"g"};renderDataStatus({backend:{state:"missing-runtime",message:"WSL 실행기를 찾지 못했습니다."},bus:{}})',w.context);
    check(w.el('routeBtn').disabled && w.el('backendStatus').textContent.includes('WSL 실행기'),'missing backend blocks route before request');
  }
  {
    const w=world();
    const routeId='b'.repeat(32);
    vm.runInContext(`localStorage.setItem(HISTORY_KEY, JSON.stringify([{routeId:'${routeId}',startName:'출발',endName:'도착',savedAtLabel:'11. 30.'}]));renderRouteHistory()`,w.context);
    check(w.el('recentRoutes').innerHTML.includes(routeId),'recent saved route rendered');
    const loading=vm.runInContext(`loadSavedRoute('${routeId}')`,w.context);
    check(w.requests[0].url===`/api/routes/${routeId}`,'saved route endpoint used');
    w.reply(0,{ok:false,error:'해당 경로 결과는 보관소로 이동되어 링크로 다시 열 수 없습니다.'},false,410);
    await loading;
    check(JSON.parse(w.storage.get('nightway.routeHistory.v1')).length===0,'archived saved route removed from local history');
    check(w.el('recentRoutes').innerHTML.includes('저장된 결과 없음') && w.el('loadRecentBtn').disabled,'empty recent route controls updated');
    check(w.el('content').textContent.includes('보관소'),'archived route reason shown');
  }
  {
    const w=world();
    vm.runInContext('state.backendReady=true',w.context);
    w.input('startSearch','홍대');w.runTimers();
    check(w.requests[0].url==='/api/nodes?q=%ED%99%8D%EB%8C%80','encoded official stop search');
    w.reply(0,[{id:'SEOUL_STOP_113000414',officialStopId:'113000414',name:'홍대입구역',type:'심야버스',routes:['N51'],services:[{routeName:'N51',sequence:67,nextStopName:'동교동삼거리',previousStopName:'연희104고지앞.구성산회관'}]}]);await tick();
    check(w.el('startResults').innerHTML.includes('N51') && w.el('startResults').children.length===1,'route names shown in search');
    check(w.el('startResults').innerHTML.includes('113000414') && w.el('startResults').innerHTML.includes('67번째') && w.el('startResults').innerHTML.includes('다음 동교동삼거리'),'official stop occurrence shown in search');
    w.pick('start');
    check(w.state().start.id==='SEOUL_STOP_113000414','start selected');
    w.input('endSearch','서울역');w.runTimers();
    w.reply(1,[{id:'SEOUL_STOP_101000028',name:'숭례문.서울역4번출구',type:'심야버스',routes:['N51']}]);await tick();w.pick('end');
    check(!w.el('routeBtn').disabled,'route enabled after two official stops');
    await w.submit();
    check(w.requests.length===2 && w.el('formError').textContent.includes('이동 예산'),'missing personal budget is shown beside the field');
    w.click('budgetPreset5000');
    check(w.el('budget').value==='5,000' && w.el('budgetPreset5000').attributes['aria-pressed']==='true','quick budget enters and highlights the amount');
    const route=w.submit();
    check(w.requests[2].url==='/api/route' && w.requests[2].options.method==='POST','route endpoint used');
    const body=JSON.parse(w.requests[2].options.body);
    check(body.start==='SEOUL_STOP_113000414' && body.end==='SEOUL_STOP_101000028','selected IDs sent');
    check(body.budget===5000,'formatted budget is sent as won');
    check(!Object.hasOwn(body,'departureTime'),'no synthetic departure sent');
    w.reply(2,{ok:true,routeId:'a'.repeat(32),data:{query:{start:body.start,end:body.end,startName:'홍대입구역',endName:'서울역'},paths:[]}});await route;
  }
  {
    const w=world();
    w.input('startSearch','홍');w.runTimers();
    w.input('startSearch','홍대');w.runTimers();
    check(w.requests.length===2,'separate autocomplete requests');
    w.reply(1,[{id:'new',name:'홍대입구역',type:'심야버스',routes:['N51']}]);await tick();
    w.reply(0,[{id:'old',name:'오래된 응답',type:'심야버스',routes:['N00']}]);await tick();
    check(w.el('startResults').innerHTML.includes('new') && !w.el('startResults').innerHTML.includes('old'),'stale response ignored');
  }
  {
    const w=world();
    vm.runInContext('state.backendReady=true;state.start={id:"SEOUL_STOP_121000011"}',w.context);
    w.input('endSearch','동대문');w.runTimers();
    const type=w.el('destinationType');
    type.value='home';type.events.change({target:type});
    w.input('homeCoordinates','127.01, 37.57');
    check(w.el('routeBtn').disabled && w.el('homeCoordinateError').textContent,'invalid home coordinates block routing');
    w.input('homeCoordinates','37.5727, 127.009');
    w.reply(0,[{id:'stale',name:'동대문',type:'심야버스'}]);await tick();
    check(!w.el('routeBtn').disabled && w.el('swapBtn').disabled && w.el('mapStyle').value==='schematic','home enables routing and uses offline map');
    check(w.el('endResults').innerHTML==='' && w.state().end.name==='집','stop search cannot replace home');
    w.input('budget','5,000');
    const pending=w.submit();
    const body=JSON.parse(w.requests[1].options.body);
    check(body.home.lat===37.5727 && body.home.lng===127.009 && !Object.hasOwn(body,'end'),'the coordinates replace the end stop ID in the request');
    w.reply(1,{ok:true,data:{query:{end:'NIGHTWAY_HOME'},paths:[]}});await pending;
    vm.runInContext('applyQueryToForm({query:{start:"s",end:HOME_NODE_ID,endLat:37.5727,endLng:127.009}})',w.context);
    check(type.value==='home' && w.el('homeCoordinates').value==='37.5727, 127.009','saved home route restores its endpoint');
    const link=vm.runInContext('renderHomeWalk({steps:[{mode:"도보",to:HOME_NODE_ID,distance:.1,fromName:"정류소",fromLat:37.57,fromLng:127,toLat:37.5727,toLng:127.009}]})',w.context);
    check(link.includes('https://map.kakao.com/link/by/walk/') && link.includes('37.5727,127.009'),'home walking link uses the last leg endpoints');
  }
  {
    const w=world();
    const routeId='a'.repeat(32);
    vm.runInContext('state.backendReady=true',w.context);
    const pending=w.click('demoCompare');
    const paths=[{label:'추천 후보 1',totalCost:2500,totalTime:47,totalDistance:8,steps:[]},{label:'추천 후보 2',totalCost:5000,totalTime:40,totalDistance:8,steps:[]}];
    w.reply(0,{ok:true,routeId,data:{query:{start:'s',end:'e',budget:5000},paths,paretoPaths:paths}});
    await pending;
    check(w.requests[1].url==='/api/visualize' && JSON.parse(w.requests[1].options.body).mapStyle==='online','matched route opens the road map automatically');
    const mapUrl=`/output/routes/${routeId}/map_online.html`;
    w.reply(1,{ok:true,routeId,mapStyle:'online',mapUrl});
    await tick();
    const frame=w.el('routeMapFrame');
    check(frame.src.includes('candidate=1') && w.el('mapContext').textContent.includes('40분'),'fastest affordable route is selected initially');
    const messages=[];
    w.context.location={origin:'http://localhost'};
    frame.contentWindow={postMessage:(message,origin)=>messages.push({message,origin})};
    const url=frame.src;
    w.click('candidateButton0');
    check(messages[0].message.index===0 && messages[0].origin==='http://localhost' && frame.src===url,'selecting a route changes the overlay without reloading the map');
    check(w.el('mapContext').textContent.includes('47분') && w.el('selectedJourney').innerHTML.includes('추천 후보 1'),'map label and journey follow the same selection');
  }
  {
    const w=world();
    vm.runInContext('state.backendReady=true;updateRouteButton()',w.context);
    const comparing=w.click('demoCompare');
    const body=JSON.parse(w.requests[0].options.body);
    check(body.start==='SEOUL_STOP_121000011' && body.end==='SEOUL_STOP_100000365' && body.budget===5000,'comparison preset runs the official scenario');
    check(w.el('demoCompare').disabled && w.el('demoHome').disabled && w.el('demoBudget5000').attributes['aria-pressed']==='true','presets wait while routing');
    w.reply(0,{ok:true,data:{query:body,paths:[]}});await comparing;
    const cheaper=w.click('demoBudget2499');
    check(JSON.parse(w.requests[1].options.body).budget===2499 && !w.el('demoBudgetPanel').hidden,'budget button runs the same comparison at the chosen budget');
    w.reply(1,{ok:true,data:{query:body,paths:[]}});await cheaper;
    const home=w.click('demoHome');
    const toHome=JSON.parse(w.requests[2].options.body);
    check(toHome.home.lat===37.5727 && !Object.hasOwn(toHome,'end') && w.el('demoBudgetPanel').hidden,'home preset runs with an example coordinate');
    w.reply(2,{ok:true,data:{query:{end:'NIGHTWAY_HOME'},paths:[]}});await home;
  }
  console.log(`PASS: ${checks} official autocomplete checks`);
}
main().catch(error=>{console.error(error);process.exitCode=1;});
