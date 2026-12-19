const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../scripts/schematic_map.py'),'utf8');
const script=source.match(/<script>\n([\s\S]*?)<\/script>/)[1];
function element(index,hidden=false){return {dataset:{route:String(index),panel:String(index)},attributes:{hidden},
  addEventListener(event,callback){this.callback=callback;},
  setAttribute(name,value){this.attributes[name]=value;},
  toggleAttribute(name,on){this.attributes[name]=on;}};}
const buttons=[element(0),element(1)],panels=[element(0),element(1,true),element(0),element(1,true)];
const document={querySelectorAll(selector){return selector==='[data-route]'?buttons:panels;}};
new vm.Script(script).runInNewContext({document});
buttons[1].callback();
assert.equal(buttons[1].attributes['aria-pressed'],'true');
assert.equal(buttons[0].attributes['aria-pressed'],'false');
assert.equal(panels[0].attributes.hidden,true);
assert.equal(panels[1].attributes.hidden,false);
assert.equal(panels[2].attributes.hidden,true);
assert.equal(panels[3].attributes.hidden,false);
buttons[0].callback();
assert.equal(panels[0].attributes.hidden,false);
assert.equal(panels[1].attributes.hidden,true);
new vm.Script(script).runInNewContext({document,location:{search:'?candidate=1'},URLSearchParams});
assert.equal(buttons[1].attributes['aria-pressed'],'true');
assert.equal(panels[1].attributes.hidden,false);
assert.equal(panels[0].attributes.hidden,true);
console.log('PASS: 11 offline map switching checks');
