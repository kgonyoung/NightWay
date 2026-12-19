const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../scripts/web_app.py'), 'utf8');
const script = source.match(/<script>([\s\S]*?)<\/script>/)[1];
const elements = new Map();
const element = () => ({innerHTML:'',textContent:'',value:'',disabled:false,addEventListener(){}});
const document = {getElementById(id) { if (!elements.has(id)) elements.set(id, element()); return elements.get(id); }};
const context = vm.createContext({document});
new vm.Script(script, {filename:'nightway-inline-ui.js'}).runInContext(context);
let checks = 0;
function check(value, label) { assert.ok(value, label); checks += 1; }

const data = {
  schemaVersion:2,
  query:{start:'s',startName:'홍대입구역',end:'g',endName:'숭례문.서울역4번출구',budget:40000,maxWalkTime:30},
  fareModel:{version:'bus-boarding-v1'},
  dataModel:{sourceKind:'official-static-snapshot',prototype:false,estimatedTravelTimes:true,busWaitingTimeIncluded:false,syntheticServices:[],graphNodes:1490,graphEdges:6768},
  paths:[{label:'Dijkstra 최단시간',algo:'dijkstra',totalCost:2500,totalTime:29,totalDistance:5.1,totalWalkTime:2,busBoardings:1,bikeRentals:0,visitedCount:570,elapsedUs:977,steps:[
    {mode:'도보',routeId:'',busBoarding:false,bikeAction:'',from:'s',to:'m',fromName:'홍대입구역',toName:'홍대입구역',cost:0,time:2,distance:.1},
    {mode:'버스',routeId:'SEOUL_ROUTE_117000002',busBoarding:true,bikeAction:'',from:'m',to:'g',fromName:'홍대입구역',toName:'숭례문.서울역4번출구',cost:2500,time:27,distance:5},
  ]}],
  paretoPaths:[], paretoSearch:{complete:true},
  budgetAnalysis:{version:'budget-fit-v1',requestedBudget:40000,affordable:true,minimumRequiredCost:2500,shortfall:0,fastestAffordableCost:2500,remainingAfterFastest:37500,limitingConstraint:'none'},
  routingModel:{version:'edge-route-cache-v1',routedEdges:0,walkEdges:0,bikeEdges:0,taxiEdges:0,strictRoadCoverage:false,prunedFallbackEdges:0,fallbackEdgesRemain:true},
  liveArrivalStatus:{state:'ready',configured:true,transportSecurity:'https',advisoryOnly:true,usedForRouting:false},
  snapshotCompatibility:{state:'current',savedSourceDate:'2026-11-02',currentSourceDate:'2026-11-02'},
  officialServiceWindows:{sourceUpdatedAt:'2026-03-20',sourceUrl:'https://news.seoul.go.kr/traffic/archives/27974',advisoryOnly:true,directionSpecific:false,exactDepartures:false,services:[
    {routeName:'N51',routeId:'SEOUL_ROUTE_117000002',terminals:['시흥동','하계동'],firstDeparture:'23:50',lastDeparture:'03:35',headwayMinMinutes:25,headwayMaxMinutes:30}
  ]}
};
context.data = data;
check(vm.runInContext('renderPaths(data)', context) === true, 'official route renders');
let output = elements.get('content').innerHTML;
check(output.includes('<h2>홍대입구역 → 숭례문.서울역4번출구</h2>'), 'route endpoints are the result heading');
check(output.includes('예산 내 최단시간 추천') && output.includes('남는 예산은 37,500원'), 'budget recommendation summary');
check(output.includes('이 결과는 심야버스·도보 기준입니다'), 'older bus-only results state their transport coverage');
check(output.includes('<summary>탐색 분석과 데이터</summary>'), 'technical results are grouped in an expandable panel');
check(output.includes('버스 스냅샷 일치 확인'), 'current bus snapshot status');
check(output.includes('버스 · N51'), 'official route label');
check(output.includes('새 탑승'), 'boarding state');
check(output.includes('도보 2분 · 버스 탑승 1회 · 환승 없음'), 'candidate burden rendered');
check(output.includes('<b>최소 환승</b><span>환승 없음</span>'), 'minimum transfer metric rendered');
check(output.includes('같은 이름의 다른 정류소로 도보 이동') && output.includes('정류소 s → m'), 'same-name stops distinguished');
check(output.includes('공식 정류소·노선 순서 기반 정적 탐색'), 'static limitation');
check(output.includes('실시간 도착·교통 상황은 반영하지 않습니다'), 'real-time limitation');
check(output.includes('공식 운행시간 참고') && output.includes('23:50~03:35'), 'official service advisory');
check(output.includes('방향별 정류소 출발시각') && output.includes('대기시간을 계산하지 않았습니다'), 'service range limitation');
check(output.includes('첫 버스 실시간 도착 확인') && output.includes('N51 · 홍대입구역 도착 확인'), 'live arrival action rendered');
check(output.includes('&quot;minutesToStop&quot;:2'), 'walk time to first boarding embedded');
context.arrivalData = {arrivals:[
  {order:1,message:'곧 도착 <script>',estimatedSeconds:61,remainingStops:1,vehicleNumber:'서울 70',lastBus:true},
  {order:2,message:'5분 후',estimatedSeconds:300,remainingStops:3,lastBus:false}
],cacheHit:true,cacheAgeSeconds:3.2,cacheTtlSeconds:20};
context.arrivalScenarios = [{label:'Dijkstra 최단시간',totalTime:29,minutesToStop:2}];
const arrivalHtml = vm.runInContext('renderArrivalPayload(arrivalData, arrivalScenarios)', context);
check(arrivalHtml.includes('약 2분') && arrivalHtml.includes('막차 표시'), 'live arrival details rendered');
check(arrivalHtml.includes('&lt;script&gt;') && !arrivalHtml.includes('<script>'), 'live arrival message escaped');
check(arrivalHtml.includes('3초 전 조회 결과 재사용') && arrivalHtml.includes('20초 서버 캐시'), 'live arrival cache freshness rendered');
check(arrivalHtml.includes('대기 약 3분') && arrivalHtml.includes('참고 총시간 32분'), 'walk-adjusted live wait estimate rendered');
check(vm.runInContext('liveWaitEstimates({arrivals:[{order:1,estimatedSeconds:30}]}, arrivalScenarios)[0].available', context) === false, 'already-passing vehicle is not counted as catchable');
context.missingArrivalData = {liveArrivalStatus:{state:'key-missing'}};
context.boardingPaths = data.paths;
const unavailableArrivalHtml = vm.runInContext('renderLiveArrivalPanel(missingArrivalData, boardingPaths)', context);
check(unavailableArrivalHtml.includes('SEOUL_BUS_API_KEY') && !unavailableArrivalHtml.includes('arrival-check'), 'missing key disables arrival action before click');
context.blockedArrivalData = {liveArrivalStatus:{state:'insecure-blocked'}};
const blockedArrivalHtml = vm.runInContext('renderLiveArrivalPanel(blockedArrivalData, boardingPaths)', context);
check(blockedArrivalHtml.includes('HTTP') && blockedArrivalHtml.includes('NIGHTWAY_ALLOW_INSECURE_BUS_API=1') && !blockedArrivalHtml.includes('arrival-check'), 'insecure transport disables arrival action before click');
check(!output.includes('시연 연결') && !output.includes('가상 운행표') && !output.includes('따릉이 대여'), 'removed demo content');

context.summaryPath = data.paths[0];
const summary = vm.runInContext('buildRouteSummary(data, summaryPath)', context);
check(summary.includes('홍대입구역 → 숭례문.서울역4번출구'), 'summary endpoints');
check(summary.includes('같은 이름의 다른 정류소로 도보 이동 (정류소 s → m)'), 'summary distinguishes same-name stops');
check(summary.includes('버스 탑승 1회 · 환승 0회'), 'summary includes boarding and transfer burden');
check(summary.includes('공식 정류소·노선 순서 기반 안내'), 'summary limitation');
context.multiStopPath = {label:'경유 정류소 검증', steps:[
  {mode:'버스',busBoarding:true,routeId:'N51',from:'s',to:'m',fromName:'출발',toName:'중간',cost:2500,time:3},
  {mode:'버스',busBoarding:false,routeId:'N51',from:'m',to:'g',fromName:'중간',toName:'도착',cost:0,time:4},
  {mode:'버스',busBoarding:true,routeId:'N51',from:'g',to:'z',fromName:'도착',toName:'다음',cost:2500,time:5}
]};
const grouped = vm.runInContext('renderSelectedJourney(data, multiStopPath)', context);
check(grouped.includes('출발 → 도착') && grouped.includes('2,500원 · 7분') && grouped.includes('<li>중간</li>'), 'continuing on the same bus is grouped and stops remain accessible');
check(grouped.includes('도착 → 다음') && grouped.includes('2,500원 · 5분'), 'reboarding the same route starts a new ride');
check(grouped.includes('data-start-step="0" data-end-step="2"') && grouped.includes('data-start-step="2" data-end-step="3"'), 'each map button focuses all steps belonging to its ride');
context.legacySnapshotData = {snapshotCompatibility:{state:'unverified',currentSourceDate:'2026-11-02'}};
const legacySnapshotWarning = vm.runInContext('renderSnapshotCompatibility(legacySnapshotData)', context);
check(legacySnapshotWarning.includes('자료 일치 여부 미확인') && legacySnapshotWarning.includes('2026-11-02'), 'legacy snapshot warning rendered');

context.legacyBurdenPath = {steps:[
  {mode:'도보',time:4},
  {mode:'버스',busBoarding:true,time:10},
  {mode:'버스',busBoarding:false,time:5},
  {mode:'도보',time:3},
  {mode:'버스',busBoarding:true,time:8},
  {mode:'따릉이',bikeAction:'대여',time:1}
]};
const legacyBurden = JSON.parse(vm.runInContext('JSON.stringify(pathBurden(legacyBurdenPath))', context));
check(legacyBurden.busBoardings === 2 && legacyBurden.transfers === 1 && legacyBurden.walkMinutes === 7 && legacyBurden.bikeRentals === 1, 'burden fallback derived from legacy steps');

data.paths[0].steps[1].routeId = '<img src=x onerror="bad">';
vm.runInContext('renderPaths(data)', context);
output = elements.get('content').innerHTML;
check(output.includes('&lt;img') && !output.includes('<img src=x'), 'route id escaped');

context.budgetPaths = [
  {label:'절약',totalCost:2500,totalTime:47,totalDistance:8,steps:[]},
  {label:'빠름',totalCost:5000,totalTime:40,totalDistance:8,steps:[]}
];
context.budgetData = {query:{budget:5000,maxWalkTime:30}};
const budgetHtml = vm.runInContext('renderBudgetDecision(budgetData, budgetPaths)', context);
check(budgetHtml.includes('5,000원 · 40분') && budgetHtml.includes('2,500원을 아끼는 대신 7분 더'), 'budget tradeoff explained');
context.blockedBudgetData = {query:{budget:2499,maxWalkTime:30},budgetAnalysis:{minimumRequiredCost:2500,shortfall:1}};
const blockedBudgetHtml = vm.runInContext('renderBudgetDecision(blockedBudgetData, [])', context);
check(blockedBudgetHtml.includes('1원 부족') && blockedBudgetHtml.includes('최소 비용은 2,500원'), 'budget shortfall explained');

data.paths = [];
data.budgetAnalysis = {version:'budget-fit-v1',requestedBudget:2499,affordable:false,minimumRequiredCost:2500,shortfall:1,fastestAffordableCost:null,remainingAfterFastest:null,limitingConstraint:'budget'};
data.query.budget = 2499;
check(vm.runInContext('renderPaths(data)', context) === false, 'empty route rejected');
check(elements.get('content').innerHTML.includes('1원 부족'), 'empty route gives budget reason');

const origin = [37.54, 127.07];
const transfer = [37.55, 126.86];
const taxiStart = [37.551, 126.86];
const taxiEnd = [37.658, 126.775];
const destination = [37.659, 126.775];
const kakaoSteps = [
  {from: origin, to: transfer, color: '#2196F3', geometry: null, showStops: true},
  {from: transfer, to: transfer, color: '#9C27B0', pointOnly: true},
  {from: transfer, to: destination, color: '#FF5722', geometry: [taxiStart, taxiEnd]},
];
const kakaoSource = fs.readFileSync(path.join(__dirname, '../scripts/kakao_map.py'), 'utf8');
const kakaoScript = kakaoSource.match(/<script>([\s\S]*?)<\/script>/)[1]
  .replace('{{ endpoints | tojson }}', '[]')
  .replace('{{ candidates | tojson }}', JSON.stringify([kakaoSteps]));
const mapLines = [];
const mapNote = {};
const sdkTag = {};
class Overlay {}
class MockMap { addControl() {} setBounds() {} }
class Bounds { extend() {} }
class InfoWindow { close() {} }
class Polyline { constructor(options) { mapLines.push(options); } }
class LatLng { constructor(lat, lng) { this.point = [lat, lng]; } }
const maps = {Map: MockMap, LatLng, LatLngBounds: Bounds, InfoWindow, Polyline, Circle: Overlay,
  MapTypeControl: Overlay, ZoomControl: Overlay, ControlPosition: {}, event: {addListener() {}}, load: init => init()};
vm.runInNewContext(kakaoScript, {
  window: {location: {search: ''}, kakao: {maps}, addEventListener() {}}, URLSearchParams,
  document: {body: {dataset: {}}, head: {appendChild() {}}, createElement: () => sdkTag, getElementById: () => mapNote},
  setTimeout() {}, clearTimeout() {},
});
sdkTag.onload();
const visibleLines = JSON.parse(JSON.stringify(mapLines.filter(line => line.strokeColor !== '#ffffff')
  .map(line => [line.strokeStyle, line.path.map(position => position.point)])));
assert.deepEqual(visibleLines, [
  ['shortdot', [origin, transfer]], ['solid', [taxiStart, taxiEnd]],
  ['shortdot', [transfer, taxiStart]], ['shortdot', [taxiEnd, destination]],
]);
check(!mapNote.hidden && mapNote.textContent.includes('참고선'), 'Kakao map labels missing geometry and endpoint connections');
console.log(`PASS: ${checks} official UI render checks`);
