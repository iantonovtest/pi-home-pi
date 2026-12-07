// Dispatches a device object to the right card renderer based on cardType.
import { airconCard } from "./aircon.js";
import { tvCard } from "./tv.js";
import { airPurifierCard } from "./airPurifier.js";
import { vacuumCard } from "./vacuum.js";
import { powerMeterCard } from "./powerMeter.js";
import { waterHeaterCard } from "./waterHeater.js";
import { heosCard } from "./heos.js";
import { simpleCard, advancedCard } from "./simple.js";

export function deviceCard(device, deviceMap) {
  if (device.cardType === "aircon") return airconCard(device, deviceMap);
  if (device.cardType === "tv") return tvCard(device);
  if (device.cardType === "airpurifier") return airPurifierCard(device);
  if (device.cardType === "vacuum") return vacuumCard(device);
  if (device.cardType === "powermeter") return powerMeterCard(device, deviceMap);
  if (device.cardType === "waterheater") return waterHeaterCard(device);
  if (device.cardType === "heos") return heosCard(device);
  return device.cardType === "advanced" ? advancedCard(device) : simpleCard(device);
}
