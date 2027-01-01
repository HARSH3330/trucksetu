import {useState} from 'react'
import {GOODS_PRESETS, choosePreset, flipsSize, selectedPreset, sizeReminder} from '../lib/goods-presets'
import ChoiceGroup from './ChoiceGroup'

type Props={category:string;packaging:string;per_item:boolean;sizesEntered:boolean;onChange:(patch:{category?:string;packaging?:string;per_item?:boolean})=>void}

const OPTIONS=GOODS_PRESETS.map(({key,label})=>({value:key,label}))

/** What is being moved, as buttons. Fills category, packaging and the size question; never weight or size. */
export default function GoodsPresets({category,packaging,per_item,sizesEntered,onChange}:Props){
  const [typed,setTyped]=useState<string|null>(null)
  const [remind,setRemind]=useState(false)
  const current={category,packaging,per_item}
  const selected=selectedPreset(category,typed)
  const choose=(key:string)=>{
    const patch=choosePreset(key,current)
    setTyped(key==='other'?patch.category:null)
    if(flipsSize(current,patch,sizesEntered))setRemind(true)
    onChange(patch)
  }
  const type=(value:string)=>{setTyped(value);onChange({category:value})}
  return <>
    <ChoiceGroup legend="Type of goods" options={OPTIONS} value={selected} onChange={choose}/>
    {selected==='other'&&<label>Goods category<input required type="text" minLength={2} maxLength={100} value={category} onChange={event=>type(event.target.value)}/></label>}
    <div role="status">{remind&&sizesEntered&&<p className="demand-note">{sizeReminder(current)}</p>}</div>
  </>
}
