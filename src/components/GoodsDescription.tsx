import React from 'react'
import type {DemandCargo} from '../lib/demand-types'

/** The customer's own words about the goods, so a truck owner can decide whether to bid. */
export default function GoodsDescription({cargo,notes}:{cargo:DemandCargo;notes?:string|null}){
  return <div className="goods-description"><b>Customer&apos;s description</b><p>{cargo.description}</p>{cargo.packaging_type&&<small>Packaging: {cargo.packaging_type}</small>}{notes&&<><b className="goods-notes">Other requirements</b><p>{notes}</p></>}</div>
}
