import {useId} from 'react'
import './ChoiceGroup.css'

export type Choice={value:string;label:string;hint?:string;disabled?:boolean}

/** One question answered by tapping a large button. Real radio inputs, so keyboards, screen readers and `required` work natively. */
export default function ChoiceGroup({legend,options,value,onChange,required=true}:{legend:string;options:Choice[];value:string;onChange:(value:string)=>void;required?:boolean}){
  const name=useId()
  return <fieldset className="choice-buttons"><legend>{legend}</legend><div className="choice-options">{options.map(option=><label key={option.value} className="choice-option">
    <input type="radio" name={name} value={option.value} checked={value===option.value} disabled={option.disabled} required={required} onChange={()=>onChange(option.value)}/>
    <span className="choice-text"><b>{option.label}</b>{option.hint&&<small>{option.hint}</small>}</span>
  </label>)}</div></fieldset>
}
