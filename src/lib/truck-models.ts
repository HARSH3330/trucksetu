/**
 * Common Indian truck models and their load-body size in metres, from the TransivoX owner's truck list.
 * Where the list gives a range (for example 2.4–2.7 m) the smaller value is used, so a load is never
 * matched to a truck that might be too small. Owners can still change every number after picking.
 */
export type TruckModel={id:string;name:string;length:string;width:string;height:string}

export const TRUCK_MODELS:TruckModel[]=[
  {id:'tata-ace',name:'Tata Ace class',length:'3.8',width:'1.5',height:'1.85'},
  {id:'bolero-pickup',name:'Bolero Pickup classic',length:'5.215',width:'1.7',height:'1.865'},
  {id:'lcv-14',name:'LCV 14 feet',length:'4.27',width:'1.83',height:'1.83'},
  {id:'lcv-17',name:'LCV 17 feet',length:'5.18',width:'1.83',height:'2.13'},
  {id:'sxl-32',name:'SXL 32 feet',length:'9.8',width:'2.4',height:'2.4'},
  {id:'ft-19',name:'19 feet',length:'5.8',width:'2.1',height:'2.1'},
  {id:'ft-22',name:'22 feet',length:'6.7',width:'2.1',height:'2.1'},
  {id:'ft-24',name:'24 feet',length:'7.3',width:'2.3',height:'2.1'},
  {id:'ft-32',name:'32 feet',length:'9.754',width:'2.438',height:'2.438'},
]

export function truckModelSize(id:string):{length:string;width:string;height:string}|null{
  const model=TRUCK_MODELS.find(item=>item.id===id)
  return model?{length:model.length,width:model.width,height:model.height}:null
}
