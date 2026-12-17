const el = id => document.getElementById(id);
const titles = ['Рубин','Сапфир','Золото','Пряник','Пингвин','Аметист'];
const prices = [0,50,100,150,200,300];
const slots = [[46,21],[59,27],[34,33],[50,38],[66,42],[25,46],[41,49],[57,53],[75,55],
  [32,59],[48,63],[65,65],[19,68],[35,72],[53,75],[76,77],[22,83],[40,85],[61,86],[83,85]];
const guests = ['Luna','Nord','Кекс','Mira','Fox','Сова','Neo','Снег','Max','Рысь'];
const others = guests.map((name,n)=>({name,slot:n*2,id:n%6}));
const owned = new Set([0]);
const mine = [];
let balance = 850, mode = 'all', selected = 0, guest;
const channel = new URLSearchParams(location.search).get('channel');
if(channel) document.querySelector('h1').textContent = 'Ёлка @'+channel;

function position(node,x,y){
  node.style.left=x+'%';
  node.style.top=y+'%';
}
for(let row=0; row<5; row++){
  const count=7+row*3;
  for(let n=0;n<count;n++){
    const t=n/(count-1);
    const bulb=document.createElement('b');
    position(bulb,50+(t-.5)*(29+row*10),22+row*14+5*Math.sin(Math.PI*t));
    bulb.style.animationDelay=-(n*1.3%2)+'s';
    el('tree').append(bulb);
  }
}
function button(parent,label,click,id){
  const node=document.createElement('button');
  node.textContent=label;
  node.onclick=click;
  if(id!==undefined){
    const icon=document.createElement('i');
    icon.style.backgroundPosition=(id%3*50)+'% '+(id>=3?100:0)+'%';
    node.prepend(icon);
  }
  el(parent).append(node);
  return node;
}
function show(next, id=0){
  mode=next;
  selected=id;
  render();
}
for(const key of ['mine','all','shop']) el(key).onclick=()=>show(key);
function place(slot){
  const old=mine.find(item=>item.id===selected);
  if(old) old.slot=slot;
  else mine.push({name:'Вы',slot,id:selected});
  show('mine',selected);
}
function render(){
  for(const key of ['branches','items','actions']) el(key).replaceChildren();
  for(const key of ['mine','all','shop']) el(key).classList.toggle('selected',mode===key);
  const current=mine.find(item=>item.id===selected);
  const action=(label,fn)=>button('actions',label,fn);
  let visible=mine;
  let message='';
  if(mode==='all'){
    visible=others.concat(mine.slice(0,1));
    message='Нажмите на игрушку, чтобы увидеть ёлку участника.';
    action(mine.length?'Мои игрушки':'Повесить бесплатный шар',()=>show('mine'));
    for(const entry of visible) button('items',entry.name,()=>visit(entry));
  }else if(mode==='guest'){
    visible=[guest,{id:(guest.id+1)%6,slot:3},{id:(guest.id+4)%6,slot:15}];
    message='Главная игрушка · '+titles[guest.id];
    action('Вернуться к общей ёлке',()=>show('all'));
  }else{
    const shopping=mode==='shop';
    for(const [id,title] of titles.entries()){
      if(!shopping&&!owned.has(id)) continue;
      const label=title+(owned.has(id)?(shopping?' ✓':''):' · '+prices[id]);
      button('items',label,()=>show(mode,id),id).classList.toggle('selected',selected===id);
    }
    if(shopping){
      const preview=mine[0]?.slot??7;
      visible=[{id:selected,slot:preview,name:'Примерка'},...mine.slice(1).filter(t=>t.id!==selected)];
      message='Примерка · '+titles[selected]+' · На счету '+balance+' монет';
      if(owned.has(selected)) action('К моей ёлке',()=>show('mine',selected));
      else if(balance>=prices[selected]) action('Купить за '+prices[selected],()=>{
        balance-=prices[selected];
        owned.add(selected);
        show('mine',selected);
      });
      else message+=' · Не хватает монет';
    }else{
      message=titles[selected]+' · Выберите свободное место (+).';
      if(mine.length===5&&!current) message='Сначала снимите одну из пяти игрушек.';
      else slots.forEach((point,slot)=>{
        // Keep the entire private layout eligible for promotion to the public tree.
        if(others.concat(mine).some(item=>item.slot===slot)) return;
        const target=button('branches','+',()=>place(slot));
        target.className='slot';
        target.setAttribute('aria-label','Ветка '+(slot+1));
        position(target,...point);
      });
      if(current){
        if(current!==mine[0]) action('Сделать главной',()=>{
          mine.splice(mine.indexOf(current),1);
          mine.unshift(current);
          render();
        });
        else message+=' Это главная игрушка.';
        action('Снять',()=>{mine.splice(mine.indexOf(current),1);render();});
      }
    }
  }
  el('heading').textContent=({all:'Участники · '+visible.length,guest:'Ёлка · '+guest?.name,
    mine:'Мои игрушки · '+mine.length+' / 5',shop:'Зимняя коллекция'})[mode];
  el('info').textContent=message;
  for(const entry of visible){
    const toy=button('branches','',()=>{
      if(mode==='all') visit(entry);
      else if(mode==='mine') show('mine',entry.id);
      else el('info').textContent=entry.name+' · '+titles[entry.id];
    },entry.id);
    toy.title=entry.name+' · '+titles[entry.id];
    toy.setAttribute('aria-label',toy.title);
    position(toy,...slots[entry.slot]);
  }
}
function visit(entry){
  guest=entry;
  show(entry.name==='Вы'?'mine':'guest',entry.id);
}
function motion(still){
  document.body.classList.toggle('still',still);
  el('motion').textContent=still?'Включить движение':'Остановить движение';
}
motion(matchMedia('(prefers-reduced-motion: reduce)').matches);
el('motion').onclick=()=>motion(!document.body.classList.contains('still'));
render();
