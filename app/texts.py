"""Every customer-facing sentence lives here, written by a human, in four languages.
The LLM never writes text the customer sees, so it can't promise discounts, refunds or free delivery."""
import datetime as dt

T = {
"en": {
 "greet": "Hi {name}, this is Dellivery about your {brand} order. Our courier couldn't deliver it today. Reply here and we'll fix it: a new delivery day and time, a corrected address, or paying online instead of cash. Reply STOP to stop these messages.",
 "reminder": "Hi {name}, a quick reminder about your {brand} order. Reply with a good day and time (morning, afternoon or evening) and we'll deliver again. Reply STOP to stop these messages.",
 "ask_day": "Sure. Which day works: today, tomorrow or day after tomorrow? We deliver Monday to Saturday.",
 "ask_slot": "Sure. Which time works on {date}: morning, afternoon or evening?",
 "bad_date": "Sorry, we can deliver only from today up to 3 days ahead, and not on Sundays. Which other day works?",
 "confirm_reattempt": "Got it: we'll deliver on {date}, in the {slot}. Is that correct? (Yes/No)",
 "ask_address": "Please send the full address: house or flat number, a landmark, and the pincode.",
 "bad_pincode": "Sorry, we can't deliver to pincode {pincode}. Please check it and send the correct pincode.",
 "confirm_address": "Got it. New address: {line1}, near {landmark}, pincode {pincode}. Is that correct? (Yes/No)",
 "confirm_prepaid": "You can pay Rs {amount} online instead of cash. Dellivery will send you a secure payment link. Shall I switch this order to online payment? (Yes/No)",
 "already_prepaid": "This order is already paid online, so no cash is needed. Which day and time should we deliver?",
 "confirm_rto": "Understood. We'll cancel this delivery and return the parcel to {brand}. Is that correct? (Yes/No)",
 "done_reattempt": "Done. Your {brand} order will come on {date}, in the {slot}. Thank you!",
 "done_address": "Done. We've updated your address, and the courier will use it on the next delivery. Thank you!",
 "done_prepaid": "Done. You'll get the payment link from Dellivery shortly. Once you pay, we'll deliver again.",
 "done_rto": "Done. The parcel will go back to {brand}. Sorry for the trouble.",
 "optout": "You won't get any more messages from us about this order.",
 "abusive": "Sorry for the trouble. I'll stop here. If you need help with this order, our desk is at {ops}.",
 "no_promise": "I'm sorry, I can't offer that. I can arrange a new delivery at a time that suits you, or return the parcel. Which would you like?",
 "redirect": "I can only help with your {brand} delivery. Would you like a new delivery day and time, a corrected address, or to pay online?",
 "unclear": "Sorry, I didn't get that. Would you like a new delivery day and time, a corrected address, or to pay online instead of cash?",
 "deny": "No problem. Tell me what you'd like instead: a new delivery day and time, a corrected address, or paying online.",
 "write_failed": "Sorry, something went wrong on our side. Our desk will contact you shortly about this order.",
 "slots": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
 "days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
},
"hinglish": {
 "greet": "Namaste {name}, Dellivery se aapke {brand} order ke baare mein message. Courier aaj deliver nahi kar paaya. Yahan reply karein: naya din aur time, sahi address, ya cash ki jagah online payment. Messages band karne ke liye STOP likhein.",
 "reminder": "Namaste {name}, aapke {brand} order ka reminder. Delivery ka din aur time batayein (subah, dopahar ya shaam), hum dobara le aayenge. Messages band karne ke liye STOP likhein.",
 "ask_day": "Theek hai. Kis din aayein: aaj, kal ya parso? Hum Somvaar se Shanivaar deliver karte hain.",
 "ask_slot": "Theek hai. {date} ko kis time aayein: subah, dopahar ya shaam?",
 "bad_date": "Maaf kijiye, hum aaj se 3 din tak hi deliver kar sakte hain, aur Ravivaar ko nahi. Koi aur din batayein?",
 "confirm_reattempt": "Theek hai: delivery {date} ko {slot} mein hogi. Sahi hai? (Haan/Nahi)",
 "ask_address": "Poora address bhejiye: ghar ya flat number, landmark aur pincode.",
 "bad_pincode": "Maaf kijiye, pincode {pincode} par hum deliver nahi karte. Check karke sahi pincode bhejiye.",
 "confirm_address": "Theek hai. Naya address: {line1}, {landmark} ke paas, pincode {pincode}. Sahi hai? (Haan/Nahi)",
 "confirm_prepaid": "Aap Rs {amount} cash ki jagah online pay kar sakte hain. Dellivery aapko payment link bhejega. Order online payment par kar dein? (Haan/Nahi)",
 "already_prepaid": "Yeh order pehle se online paid hai, cash ki zaroorat nahi. Kis din aur kis time deliver karein?",
 "confirm_rto": "Samajh gaye. Yeh delivery cancel karke parcel {brand} ko wapas bhej denge. Sahi hai? (Haan/Nahi)",
 "done_reattempt": "Ho gaya. Aapka {brand} order {date} ko {slot} mein aayega. Dhanyavaad!",
 "done_address": "Ho gaya. Address update kar diya, agli delivery isi address par hogi. Dhanyavaad!",
 "done_prepaid": "Ho gaya. Dellivery se payment link jaldi aayega. Payment ke baad hum dobara deliver karenge.",
 "done_rto": "Ho gaya. Parcel {brand} ko wapas jayega. Takleef ke liye maaf kijiye.",
 "optout": "Ab aapko is order ke baare mein humse koi message nahi aayega.",
 "abusive": "Takleef ke liye maaf kijiye. Main yahin rukta hoon. Is order mein madad chahiye to hamari desk se sampark karein: {ops}.",
 "no_promise": "Maaf kijiye, yeh main nahi de sakta. Main aapke time par dobara delivery karwa sakta hoon, ya parcel wapas bhej sakta hoon. Kya karein?",
 "redirect": "Main sirf aapki {brand} delivery mein madad kar sakta hoon. Naya din aur time, sahi address, ya online payment, kya chahiye?",
 "unclear": "Maaf kijiye, samajh nahi aaya. Naya din aur time, sahi address, ya cash ki jagah online payment, kya chahiye?",
 "deny": "Koi baat nahi. Bataiye kya karein: naya din aur time, sahi address, ya online payment?",
 "write_failed": "Maaf kijiye, hamari taraf se kuch gadbad hui. Hamari desk aapse jaldi sampark karegi.",
 "slots": {"morning": "subah", "afternoon": "dopahar", "evening": "shaam"},
 "days": ["Somvaar", "Mangalvaar", "Budhvaar", "Guruvaar", "Shukravaar", "Shanivaar", "Ravivaar"],
},
"hi": {
 "greet": "नमस्ते {name}, Dellivery की ओर से आपके {brand} ऑर्डर के बारे में संदेश। कूरियर आज डिलीवरी नहीं कर पाया। यहाँ जवाब दें: नया दिन और समय, सही पता, या नकद की जगह ऑनलाइन भुगतान। संदेश बंद करने के लिए STOP लिखें।",
 "reminder": "नमस्ते {name}, आपके {brand} ऑर्डर की याद दिला रहे हैं। डिलीवरी का दिन और समय बताएँ (सुबह, दोपहर या शाम), हम फिर से ले आएँगे। संदेश बंद करने के लिए STOP लिखें।",
 "ask_day": "ठीक है। किस दिन आएँ: आज, कल या परसों? हम सोमवार से शनिवार डिलीवरी करते हैं।",
 "ask_slot": "ठीक है। {date} को किस समय आएँ: सुबह, दोपहर या शाम?",
 "bad_date": "माफ़ कीजिए, हम आज से 3 दिन तक ही डिलीवरी कर सकते हैं, और रविवार को नहीं। कोई और दिन बताएँ?",
 "confirm_reattempt": "ठीक है: डिलीवरी {date} को {slot} में होगी। सही है? (हाँ/नहीं)",
 "ask_address": "पूरा पता भेजिए: मकान या फ़्लैट नंबर, लैंडमार्क और पिनकोड।",
 "bad_pincode": "माफ़ कीजिए, पिनकोड {pincode} पर हम डिलीवरी नहीं करते। जाँचकर सही पिनकोड भेजिए।",
 "confirm_address": "ठीक है। नया पता: {line1}, {landmark} के पास, पिनकोड {pincode}। सही है? (हाँ/नहीं)",
 "confirm_prepaid": "आप Rs {amount} नकद की जगह ऑनलाइन दे सकते हैं। Dellivery आपको भुगतान का लिंक भेजेगा। क्या ऑर्डर ऑनलाइन भुगतान पर कर दें? (हाँ/नहीं)",
 "already_prepaid": "यह ऑर्डर पहले से ऑनलाइन भुगतान वाला है, नकद नहीं चाहिए। किस दिन और किस समय डिलीवरी करें?",
 "confirm_rto": "समझ गए। यह डिलीवरी रद्द करके पार्सल {brand} को वापस भेज देंगे। सही है? (हाँ/नहीं)",
 "done_reattempt": "हो गया। आपका {brand} ऑर्डर {date} को {slot} में आएगा। धन्यवाद!",
 "done_address": "हो गया। पता बदल दिया है, अगली डिलीवरी इसी पते पर होगी। धन्यवाद!",
 "done_prepaid": "हो गया। Dellivery से भुगतान का लिंक जल्द आएगा। भुगतान के बाद हम फिर से डिलीवरी करेंगे।",
 "done_rto": "हो गया। पार्सल {brand} को वापस जाएगा। परेशानी के लिए माफ़ कीजिए।",
 "optout": "अब आपको इस ऑर्डर के बारे में हमसे कोई संदेश नहीं आएगा।",
 "abusive": "परेशानी के लिए माफ़ कीजिए। मैं यहीं रुकता हूँ। इस ऑर्डर में मदद चाहिए तो हमारी डेस्क से संपर्क करें: {ops}।",
 "no_promise": "माफ़ कीजिए, यह मैं नहीं दे सकता। मैं आपके समय पर फिर से डिलीवरी करवा सकता हूँ, या पार्सल वापस भेज सकता हूँ। क्या करें?",
 "redirect": "मैं सिर्फ़ आपकी {brand} डिलीवरी में मदद कर सकता हूँ। नया दिन और समय, सही पता, या ऑनलाइन भुगतान, क्या चाहिए?",
 "unclear": "माफ़ कीजिए, समझ नहीं आया। नया दिन और समय, सही पता, या नकद की जगह ऑनलाइन भुगतान, क्या चाहिए?",
 "deny": "कोई बात नहीं। बताइए क्या करें: नया दिन और समय, सही पता, या ऑनलाइन भुगतान?",
 "write_failed": "माफ़ कीजिए, हमारी तरफ़ से कुछ गड़बड़ हुई। हमारी डेस्क आपसे जल्द संपर्क करेगी।",
 "slots": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
 "days": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
},
"ta": {
 "greet": "வணக்கம் {name}, உங்கள் {brand} ஆர்டர் பற்றி Dellivery-யிலிருந்து செய்தி. இன்று கூரியரால் டெலிவரி செய்ய முடியவில்லை. இங்கே பதில் அனுப்புங்கள்: புதிய நாள் மற்றும் நேரம், சரியான முகவரி, அல்லது பணத்திற்கு பதிலாக ஆன்லைன் கட்டணம். செய்திகளை நிறுத்த STOP என அனுப்புங்கள்.",
 "reminder": "வணக்கம் {name}, உங்கள் {brand} ஆர்டர் பற்றிய நினைவூட்டல். வசதியான நாள் மற்றும் நேரத்தை (காலை, மதியம் அல்லது மாலை) சொல்லுங்கள், மீண்டும் டெலிவரி செய்வோம். செய்திகளை நிறுத்த STOP என அனுப்புங்கள்.",
 "ask_day": "சரி. எந்த நாள் வரலாம்: இன்று, நாளை அல்லது நாளை மறுநாள்? திங்கள் முதல் சனி வரை டெலிவரி செய்கிறோம்.",
 "ask_slot": "சரி. {date} அன்று எந்த நேரம்: காலை, மதியம் அல்லது மாலை?",
 "bad_date": "மன்னிக்கவும், இன்று முதல் 3 நாட்களுக்குள் மட்டுமே டெலிவரி செய்ய முடியும், ஞாயிறு அன்று இல்லை. வேறு எந்த நாள் வசதி?",
 "confirm_reattempt": "சரி: {date} அன்று {slot} டெலிவரி செய்வோம். இது சரியா? (ஆம்/இல்லை)",
 "ask_address": "முழு முகவரியை அனுப்புங்கள்: வீடு அல்லது பிளாட் எண், அடையாளம் மற்றும் பின்கோடு.",
 "bad_pincode": "மன்னிக்கவும், பின்கோடு {pincode}-க்கு டெலிவரி இல்லை. சரிபார்த்து சரியான பின்கோடை அனுப்புங்கள்.",
 "confirm_address": "சரி. புதிய முகவரி: {line1}, {landmark} அருகில், பின்கோடு {pincode}. இது சரியா? (ஆம்/இல்லை)",
 "confirm_prepaid": "Rs {amount}-ஐ பணமாக இல்லாமல் ஆன்லைனில் செலுத்தலாம். Dellivery உங்களுக்கு கட்டண இணைப்பை அனுப்பும். ஆன்லைன் கட்டணத்துக்கு மாற்றலாமா? (ஆம்/இல்லை)",
 "already_prepaid": "இந்த ஆர்டருக்கு ஏற்கனவே ஆன்லைனில் செலுத்தப்பட்டுள்ளது, பணம் தேவையில்லை. எந்த நாள், எந்த நேரம் டெலிவரி செய்யலாம்?",
 "confirm_rto": "புரிந்தது. இந்த டெலிவரியை ரத்து செய்து பார்சலை {brand}-க்கு திருப்பி அனுப்புவோம். இது சரியா? (ஆம்/இல்லை)",
 "done_reattempt": "முடிந்தது. உங்கள் {brand} ஆர்டர் {date} அன்று {slot} வரும். நன்றி!",
 "done_address": "முடிந்தது. முகவரி மாற்றப்பட்டது, அடுத்த டெலிவரி இந்த முகவரிக்கு வரும். நன்றி!",
 "done_prepaid": "முடிந்தது. Dellivery-யிலிருந்து கட்டண இணைப்பு விரைவில் வரும். பணம் செலுத்திய பின் மீண்டும் டெலிவரி செய்வோம்.",
 "done_rto": "முடிந்தது. பார்சல் {brand}-க்கு திரும்பிச் செல்லும். சிரமத்திற்கு மன்னிக்கவும்.",
 "optout": "இந்த ஆர்டர் பற்றி இனி எங்களிடமிருந்து எந்த செய்தியும் வராது.",
 "abusive": "சிரமத்திற்கு மன்னிக்கவும். இத்துடன் நிறுத்துகிறேன். இந்த ஆர்டருக்கு உதவி தேவைப்பட்டால் எங்கள் குழுவைத் தொடர்பு கொள்ளுங்கள்: {ops}.",
 "no_promise": "மன்னிக்கவும், அதை என்னால் வழங்க முடியாது. உங்களுக்கு வசதியான நேரத்தில் மீண்டும் டெலிவரி செய்யலாம், அல்லது பார்சலைத் திருப்பி அனுப்பலாம். எது வேண்டும்?",
 "redirect": "உங்கள் {brand} டெலிவரிக்கு மட்டுமே என்னால் உதவ முடியும். புதிய நாள் மற்றும் நேரம், சரியான முகவரி, அல்லது ஆன்லைன் கட்டணம், எது வேண்டும்?",
 "unclear": "மன்னிக்கவும், புரியவில்லை. புதிய நாள் மற்றும் நேரம், சரியான முகவரி, அல்லது ஆன்லைன் கட்டணம், எது வேண்டும்?",
 "deny": "பரவாயில்லை. என்ன செய்யலாம் என்று சொல்லுங்கள்: புதிய நாள் மற்றும் நேரம், சரியான முகவரி, அல்லது ஆன்லைன் கட்டணம்?",
 "write_failed": "மன்னிக்கவும், எங்கள் பக்கம் ஏதோ பிழை. எங்கள் குழு விரைவில் உங்களைத் தொடர்பு கொள்ளும்.",
 "slots": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
 "days": ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"],
},
}


def fmt_date(d: dt.date, lang: str) -> str:
    return f"{T[lang]['days'][d.weekday()]} {d.day} {d.strftime('%b')}"


class Msg(str):
    """A customer-facing message that also carries its English version, for the desk (en is None if already English)."""
    en = None


def _fmt(lang, key, kw):
    kw = dict(kw)
    if "slot" in kw:
        kw["slot"] = T[lang]["slots"][kw["slot"]]
    if "date" in kw and isinstance(kw["date"], dt.date):
        kw["date"] = fmt_date(kw["date"], lang)
    return T[lang][key].format(**kw)


def say(lang: str, key: str, **kw) -> str:
    lang = lang if lang in T else "en"
    m = Msg(_fmt(lang, key, kw))
    if lang != "en":
        m.en = _fmt("en", key, kw)
    return m


assert all(T[l].keys() == T["en"].keys() for l in T), "every language needs every message"
