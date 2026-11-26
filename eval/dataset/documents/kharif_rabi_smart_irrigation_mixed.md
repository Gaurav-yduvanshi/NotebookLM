# Kharif-Rabi Smart Irrigation & Soil Telemetry Playbook (Bilingual Edition)

## 1. Field IoT Architecture & LoRaWAN Telemetry

Bharat Smart Krishi Grid ke under har 5-hectare cluster mein ek solar-powered LoRaWAN gateway install kiya jata hai, jo multi-depth soil moisture, electrical conductivity (EC), aur ambient canopy temperature track karta hai. Ek standard LoRaWAN gateway ki rural line-of-sight range 8.5 km hoti hai aur ismein 72 hours ka LiFePO4 battery backup diya gaya hai.

प्रत्येक फील्ड नोड से 64-byte का एन्क्रिप्टेड MQTT टेलीमेट्री पैकेट हर 15 मिनट में भेजा जाता है। यदि लगातार 3 चक्रों (45 मिनट) तक कोई पैकेट प्राप्त नहीं होता है, तो सिस्टम किसान के मोबाइल ऐप और स्थानीय क्लस्टर ऑपरेटर को "Node Offline Warning" भेज देता है।

Soil probes ko do depths par lagaya jata hai: root-zone monitoring ke liye 15 cm aur deep percolation tracking ke liye 45 cm. Root-zone sensor ki calibration accuracy +/- 2% volumetric water content (VWC) rakhi gayi hai, aur har Kharif aur Rabi season ke start se pehle laboratory gravimetric method se recalibration mandatory hai.

## 2. Soil Moisture Thresholds & Crop Stage Schedule

फसल के विकास चरण (growth stage) के अनुसार सटीक सिंचाई और फर्टिगेशन (fertigation) शेड्यूल नीचे दी गई तालिका में निर्धारित किया गया है। समय से पहले या अत्यधिक सिंचाई रोकने के लिए पंप नियंत्रक (controller) तभी चालू होता है जब मिट्टी की नमी निर्धारित ट्रिगर सीमा से नीचे आती है।

| Crop / फसल | Critical Growth Stage | Soil Moisture Trigger (VWC %) | Drip Line Pressure (Bar) | Max Soil EC Limit (dS/m) | Fertigation Ratio (N:P:K) |
|---|---|---|---|---|---|
| Wheat (गेहूँ) | Crown Root Initiation (CRI, 21 DAS) | 32% | 1.5 Bar | 1.8 dS/m | 120:60:40 kg/ha |
| Cotton (कपास) | Boll Formation & Flowering | 28% | 1.4 Bar | 2.4 dS/m | 100:50:50 kg/ha |
| Tomato (टमाटर) | Fruit Setting & Early Ripening | 36% | 1.6 Bar | 1.5 dS/m | 150:80:100 kg/ha |
| Sugarcane (गन्ना) | Grand Growth Phase | 38% | 1.8 Bar | 1.7 dS/m | 250:115:115 kg/ha |

Tomato crop ke liye EC limit sabse strict (1.5 dS/m) rakhi gayi hai kyunki high salinity se blossom-end rot ka risk badhta hai. Sugarcane ke grand growth phase mein sabse zyada soil moisture trigger (38% VWC) aur 1.8 Bar drip line pressure maintain karna zaroori hota hai.

## 3. Drip Line Maintenance & Pressure Drop SOP

यदि main manifold पर pressure 1.2 Bar से कम हो जाए (अर्थात pressure drop 25% से अधिक हो), तो ऑपरेटर को सबसे पहले sand media filter और disc filter की backwash valve 4 मिनट तक चलानी चाहिए। Agar pressure drop backwash ke baad bhi 15% se zyada rahe, to lateral sub-main flush caps khol kar 90 seconds tak sediment flushing ki jati hai.

Hard water zones (जहाँ पानी का pH 7.8 से ऊपर और calcium carbonate scaling अधिक हो) में हर 30 दिन पर acid injection flushing की जाती है। इसके लिए 85% phosphoric acid का उपयोग करके सिंचाई जल का अस्थायी pH 2.5 पर लाया जाता है और 20 मिनट तक ड्रिप लाइन में प्रवाहित करने के बाद 30 मिनट के लिए साफ पानी से फ्लश किया जाता है।

PM-KUSUM Component-B योजना के तहत 5 HP और 7.5 HP के स्टैंडअलोन सोलर कृषि पंपों पर कुल 60% सब्सिडी (30% केंद्र सरकार + 30% राज्य सरकार) और 30% संस्थागत ऋण की सुविधा उपलब्ध है, जिससे किसान को केवल 10% प्रारंभिक अंशदान देना होता है।

## 4. Mandi Advisory & Farmer Escalation Workflow

Satellite NDVI (Normalized Difference Vegetation Index) imagery ko har 5 days par field telemetry ke sath merge kiya jata hai. Jab kisi plot ka NDVI value 0.42 se niche girta hai aur simultaneous root-zone VWC threshold se upar ho, to system ise water-stress ke bajay fungal blight ya nitrogen deficiency ke roop mein flag karta hai.

Kisan Call Center aur Krishi Vigyan Kendra (KVK) विशेषज्ञों के साथ जुड़े इस प्लेटफॉर्म पर किसी भी गंभीर फसल तनाव अलर्ट का escalation SLA 30 minutes तय किया गया है। अलर्ट जारी होने के बाद किसान को हिंदी और गुजराती भाषा में स्वचालित WhatsApp वॉयस नोट और SMS द्वारा उपचार की अनुशंसा भेजी जाती है।
