/* Global UI Internationalization (English, Hindi, Marathi) for Sukrut.
 *
 * - Adds a language dropdown in the header visible on every page.
 * - Persists selection in localStorage ("sukrut_lang").
 * - Translates UI text nodes & attributes while preserving original English text
 *   so switching between EN / HI / MR is instant and lossless.
 * - Dispatches "sukrut:langchange" so complaint filing & voice intake auto-sync
 *   their submission language to the selected UI language.
 */
(() => {
  "use strict";

  const STORAGE_KEY = "sukrut_lang";
  const SUPPORTED = ["en", "hi", "mr"];

  // Exact string translations: English -> [Hindi, Marathi]
  const DICT = {
    // --- Header, Navigation & Footer ---
    "Skip to content": ["सामग्री पर जाएँ", "मजकुरावर जा"],
    "Sukrut": ["सुकृत", "सुकृत"],
    "Sukrut | Grievance redressal": ["सुकृत | शिकायत निवारण", "सुकृत | तक्रार निवारण"],
    "Home": ["होम", "मुख्यपृष्ठ"],
    "File a complaint": ["शिकायत दर्ज करें", "तक्रार नोंदवा"],
    "My complaints": ["मेरी शिकायतें", "माझ्या तक्रारी"],
    "Sign out": ["साइन आउट", "साइन आउट"],
    "Sign in": ["साइन इन", "साइन इन"],
    "Portal Home": ["पोर्टल होम", "पोर्टल मुख्यपृष्ठ"],
    "Overview": ["अवलोकन", "आढावा"],
    "All Complaints": ["सभी शिकायतें", "सर्व तक्रारी"],
    "Complaints": ["शिकायतें", "तक्रारी"],
    "Manage Supervisors": ["पर्यवेक्षक प्रबंधन", "पर्यवेक्षक व्यवस्थापन"],
    "Manage Duty Officers": ["ड्यूटी अधिकारी प्रबंधन", "ड्युटी अधिकारी व्यवस्थापन"],
    "Tasks & Loops": ["कार्य एवं लूप", "कामे आणि लूप"],
    "Hotspots": ["हॉटस्पॉट", "हॉटस्पॉट"],
    "Workbench": ["कार्यक्षेत्र", "कार्यक्षेत्र"],
    "My Queue": ["मेरी कतार", "माझी रांग"],
    "Tasks": ["कार्य", "कामे"],
    "Profile": ["प्रोफ़ाइल", "प्रोफाइल"],
    "Queue": ["कतार", "रांग"],
    "Policy Versions": ["नीति संस्करण", "धोरण आवृत्त्या"],
    "Change Password": ["पासवर्ड बदलें", "पासवर्ड बदला"],
    "Change PIN": ["पिन बदलें", "पिन बदला"],
    "Built by Team Runtime Terrors for HackFusion 4. A prototype, not an official government portal.": [
      "हैकफ्यूज़न 4 के लिए टीम रनटाइम टेरर्स द्वारा निर्मित। यह एक प्रोटोटाइप है, आधिकारिक सरकारी पोर्टल नहीं।",
      "हॅकफ्यूजन 4 साठी टीम रनटाइम टेरर्सने तयार केलेले. हा एक प्रोटोटाइप आहे, अधिकृत सरकारी पोर्टल नाही."
    ],
    "Language": ["भाषा", "भाषा"],
    "UI Language": ["UI भाषा", "UI भाषा"],

    // --- Home Page & Auth ---
    "Your complaint should not have to wait in a queue.": [
      "आपकी शिकायत को कतार में इंतज़ार नहीं करना चाहिए।",
      "तुमच्या तक्रारीला रांगेत थांबावे लागू नये."
    ],
    "Type or speak your problem. AI agents sort it, send it to the right department and set a deadline. Officers stay in charge of decisions.": [
      "अपनी समस्या लिखें या बोलकर बताएं। AI एजेंट उसे वर्गीकृत कर सही विभाग को भेजते हैं और समय-सीमा तय करते हैं। निर्णय की ज़िम्मेदारी अधिकारियों के पास रहती है।",
      "तुमची समस्या लिहा किंवा बोलून सांगा. AI एजंट तिचे वर्गीकरण करून योग्य विभागाकडे पाठवतात आणि मुदत ठरवतात. निर्णयाची जबाबदारी अधिकाऱ्यांकडे राहते."
    ],
    "You describe the problem": ["आप समस्या बताते हैं", "तुम्ही समस्या सांगता"],
    "Text or voice, in English, Hindi or Marathi.": [
      "अंग्रेज़ी, हिन्दी या मराठी में लिखकर या बोलकर।",
      "इंग्रजी, हिंदी किंवा मराठीमध्ये लिहून किंवा बोलून."
    ],
    "Personal details are masked": ["व्यक्तिगत विवरण छुपाए जाते हैं", "वैयक्तिक तपशील लपवले जातात"],
    "Then the complaint is classified and prioritised.": [
      "फिर शिकायत का वर्गीकरण और प्राथमिकता तय की जाती है।",
      "त्यानंतर तक्रारीचे वर्गीकरण आणि प्राधान्य ठरवले जाते."
    ],
    "Past and duplicate cases are checked": ["पिछले और मिलते-जुलते मामलों की जाँच होती है", "पूर्वीच्या आणि सारख्या प्रकरणांची तपासणी होते"],
    "So repeat problems are handled together.": [
      "ताकि बार-बार आने वाली समस्याओं का एक साथ समाधान हो सके।",
      "त्यामुळे वारंवार येणाऱ्या समस्या एकत्र सोडवल्या जातात."
    ],
    "The department gets it with a deadline": ["विभाग को समय-सीमा के साथ शिकायत मिलती है", "विभागाला मुदतीसह तक्रार मिळते"],
    "You can follow every step and dispute the outcome.": [
      "आप हर चरण को ट्रैक कर सकते हैं और परिणाम पर आपत्ति दर्ज कर सकते हैं।",
      "तुम्ही प्रत्येक टप्पा पाहू शकता आणि निकालावर आक्षेप नोंदवू शकता."
    ],
    "English · हिन्दी · मराठी": ["English · हिन्दी · मराठी", "English · हिन्दी · मराठी"],
    "20 departments": ["20 विभाग", "20 विभाग"],
    "Voice & text intake": ["आवाज़ और टेक्स्ट सुविधा", "आवाज आणि मजकूर नोंदणी"],
    "What you can report": ["आप किन समस्याओं की शिकायत कर सकते हैं", "तुम्ही कोणत्या तक्रारी नोंदवू शकता"],
    "Water supply": ["जल आपूर्ति", "पाणी पुरवठा"],
    "Cleanliness and garbage": ["सफ़ाई और कचरा", "स्वच्छता आणि कचरा"],
    "Roads and potholes": ["सड़कें और गड्ढे", "रस्ते आणि खड्डे"],
    "Street lights": ["स्ट्रीट लाइट", "पथदिवे"],
    "EV charging stations": ["EV चार्जिंग स्टेशन", "EV चार्जिंग स्टेशन"],
    "Waste less, keep your area clean": ["कचरा कम करें, अपना क्षेत्र स्वच्छ रखें", "कचरा कमी करा, तुमचा परिसर स्वच्छ ठेवा"],
    "Reduce": ["कम करें", "कमी करा"],
    "Buy and use only what you need, so less becomes waste.": [
      "केवल उतना ही खरीदें और उपयोग करें जितनी आवश्यकता हो, ताकि कम कचरा बने।",
      "फक्त गरजेपुरतेच खरेदी करा आणि वापरा, म्हणजे कमी कचरा तयार होईल."
    ],
    "Reuse": ["पुनः उपयोग", "पुनर्वापर"],
    "Repair, share and use things again before throwing them away.": [
      "फेंकने से पहले चीज़ों की मरम्मत करें, साझा करें और दोबारा उपयोग करें।",
      "फेकण्यापूर्वी वस्तू दुरुस्त करा, इतरांशी शेअर करा आणि पुन्हा वापरा."
    ],
    "Recycle": ["पुनर्चक्रण", "पुनर्निर्मिती"],
    "Keep wet and dry waste apart so it can be processed.": [
      "गीले और सूखे कचरे को अलग रखें ताकि उसका प्रसंस्करण हो सके।",
      "ओला आणि सुका कचरा वेगळा ठेवा जेणेकरून त्यावर प्रक्रिया करता येईल."
    ],
    "Complaints on Sukrut so far": ["सुकृत पर अब तक की शिकायतें", "सुकृतवरील आतापर्यंतच्या तक्रारी"],
    "Citizen": ["नागरिक", "नागरिक"],
    "Officer": ["अधिकारी", "अधिकारी"],
    "Create your account": ["अपना खाता बनाएं", "तुमचे खाते तयार करा"],
    "Create account": ["खाता बनाएं", "खाते तयार करा"],
    "Full name": ["पूरा नाम", "पूर्ण नाव"],
    "Taluka": ["तालुका", "तालुका"],
    "Officer post / role": ["अधिकारी पद / भूमिका", "अधिकारी पद / भूमिका"],
    "Associated department / post": ["संबंधित विभाग / पद", "संबंधित विभाग / पद"],
    "Official email": ["आधिकारिक ईमेल", "अधिकृत ईमेल"],
    "Password": ["पासवर्ड", "पासवर्ड"],
    "MFA Code (6-digit, if enabled)": ["MFA कोड (6 अंक, यदि सक्रिय हो)", "MFA कोड (6 अंकी, सुरू असल्यास)"],
    "Mobile number": ["मोबाइल नंबर", "मोबाईल नंबर"],
    "4-digit PIN": ["4-अंकीय पिन", "4-अंकी पिन"],
    "Already registered?": ["पहले से पंजीकृत हैं?", "आधीच नोंदणी केली आहे का?"],
    "New here?": ["यहाँ नए हैं?", "येथे नवीन आहात का?"],
    "Create an account": ["खाता बनाएं", "खाते तयार करा"],
    "Forgot password?": ["पासवर्ड भूल गए?", "पासवर्ड विसरलात का?"],
    "Forgot PIN?": ["पिन भूल गए?", "पिन विसरलात का?"],
    "Have an invitation token?": ["क्या आपके पास निमंत्रण टोकन है?", "तुमच्याकडे आमंत्रण टोकन आहे का?"],
    "Activate your staff account": ["अपना स्टाफ खाता सक्रिय करें", "तुमचे कर्मचारी खाते सक्रिय करा"],
    "Select officer post / role": ["अधिकारी पद / भूमिका चुनें", "अधिकारी पद / भूमिका निवडा"],
    "Select associated department / post": ["संबंधित विभाग / पद चुनें", "संबंधित विभाग / पद निवडा"],
    "Citizens registered": ["पंजीकृत नागरिक", "नोंदणीकृत नागरिक"],
    "From urban areas": ["शहरी क्षेत्रों से", "शहरी भागातून"],
    "From rural areas": ["ग्रामीण क्षेत्रों से", "ग्रामीण भागातून"],
    "Area not recorded": ["क्षेत्र दर्ज नहीं", "परिसर नोंदवलेला नाही"],
    "Solved": ["हल हुईं", "सुटलेल्या"],
    "In progress": ["प्रगति पर", "प्रगतीपथावर"],
    "Waiting": ["प्रतीक्षारत", "प्रतीक्षेत"],
    "registered": ["दर्ज", "नोंदवलेल्या"],

    // --- Citizen Dashboard ---
    "File a complaint by voice or text, or track your recent reports.": [
      "आवाज़ या टेक्स्ट से शिकायत दर्ज करें, या अपनी हालिया रिपोर्ट ट्रैक करें।",
      "आवाजाने किंवा लिहून तक्रार नोंदवा, किंवा तुमच्या अलीकडील तक्रारी पहा."
    ],
    "Talk": ["बोलें", "बोला"],
    "Speak and get a letter written for you": [
      "बोलें और अपना शिकायत पत्र तैयार पाएं",
      "बोला आणि तुमचे तक्रार पत्र तयार मिळवा"
    ],
    "Type": ["लिखें", "लिहा"],
    "Write it in your own words": [
      "अपनी समस्या अपने शब्दों में लिखें",
      "तुमची समस्या स्वतःच्या शब्दांत लिहा"
    ],
    "Your complaints": ["आपकी शिकायतें", "तुमच्या तक्रारी"],
    "Recent complaints": ["हालिया शिकायतें", "अलीकडील तक्रारी"],
    "View all →": ["सभी देखें →", "सर्व पहा →"],
    "Active": ["सक्रिय", "सक्रिय"],
    "Overdue": ["अतिदेय", "मुदतबाह्य"],
    "No complaints submitted yet. Choose": ["अभी तक कोई शिकायत दर्ज नहीं की गई है। चुनें", "अजून कोणतीही तक्रार नोंदवलेली नाही. निवडा"],
    "above to file your first report.": ["अपनी पहली रिपोर्ट दर्ज करने के लिए ऊपर से।", "तुमची पहिली तक्रार नोंदवण्यासाठी वरून."],

    // --- File a Complaint & Voice Recorder ---
    "Speak or type what is wrong, where, and since when.": [
      "बोलकर या लिखकर बताएं कि क्या समस्या है, कहाँ है और कब से है।",
      "बोलून किंवा लिहून सांगा की समस्या काय आहे, कुठे आहे आणि कधीपासून आहे."
    ],
    "How do you want to file it?": ["आप शिकायत कैसे दर्ज करना चाहते हैं?", "तुम्हाला तक्रार कशी नोंदवायची आहे?"],
    "Speak": ["बोलें", "बोला"],
    "Tap and speak in any of the three languages": [
      "टैप करें और तीनों में से किसी भी भाषा में बोलें",
      "टॅप करा आणि तिन्हीपैकी कोणत्याही भाषेत बोला"
    ],
    "Listening. Tap again to finish.": [
      "सुन रहा हूँ। समाप्त करने के लिए फिर से टैप करें।",
      "ऐकत आहे. थांबवण्यासाठी पुन्हा टॅप करा."
    ],
    "Writing your letter…": ["आपका पत्र लिखा जा रहा है…", "तुमचे पत्र लिहिले जात आहे…"],
    "Write the letter in": ["पत्र किस भाषा में लिखें", "पत्र कोणत्या भाषेत लिहायचे"],
    "Category ID": ["श्रेणी चुनें", "श्रेणी निवडा"],
    "Describe your category": ["अपनी श्रेणी का विवरण दें", "तुमच्या श्रेणीचे वर्णन करा"],
    "Area type": ["क्षेत्र का प्रकार", "परिसराचा प्रकार"],
    "Choose one": ["एक चुनें", "एक निवडा"],
    "Urban": ["शहरी", "शहरी"],
    "Rural": ["ग्रामीण", "ग्रामीण"],
    "Area or ward": ["क्षेत्र या वार्ड", "परिसर किंवा प्रभाग"],
    "Your complaint": ["आपकी शिकायत", "तुमची तक्रार"],
    "Optional photo note/attachment (saved in draft)": [
      "वैकल्पिक फ़ोटो / संलग्नक (ड्राफ़्ट में सहेजा जाएगा)",
      "पर्यायी फोटो / जोडणी (मसुद्यात जतन होईल)"
    ],
    "Auto-save ready": ["ऑटो-सेव तैयार", "ऑटो-सेव्ह तयार"],
    "Save draft": ["ड्राफ़्ट सहेजें", "मसुदा जतन करा"],
    "Review complaint": ["शिकायत की समीक्षा करें", "तक्रारीचा आढावा घ्या"],
    "Submit / Save Offline": ["जमा करें / ऑफ़लाइन सहेजें", "सादर करा / ऑफलाईन जतन करा"],
    "Review": ["समीक्षा", "आढावा"],
    "The department, priority and deadline will appear here before anything is submitted.": [
      "शिकायत जमा करने से पहले विभाग, प्राथमिकता और समय-सीमा यहाँ दिखाई देगी।",
      "तक्रार सादर करण्यापूर्वी विभाग, प्राधान्य आणि मुदत येथे दिसेल."
    ],
    "1. Describe the issue": ["1. समस्या का विवरण दें", "1. समस्या स्पष्ट करा"],
    "Pick a language, category and location.": ["भाषा, श्रेणी और स्थान चुनें।", "भाषा, श्रेणी आणि ठिकाण निवडा."],
    "2. Privacy & routing": ["2. गोपनीयता और रूटिंग", "2. गोपनीयता आणि मार्गनिश्चिती"],
    "Personal details are masked automatically.": ["व्यक्तिगत विवरण अपने-आप छुपाए जाते हैं।", "वैयक्तिक तपशील आपोआप लपवले जातात."],
    "3. Confirm & track": ["3. पुष्टि करें और ट्रैक करें", "3. खात्री करा आणि ट्रॅक करा"],
    "Submit once you verify the deadline and department.": ["समय-सीमा और विभाग की जाँच करके जमा करें।", "मुदत आणि विभागाची खात्री करून सादर करा."],
    "Submit complaint": ["शिकायत जमा करें", "तक्रार सादर करा"],
    "Edit details": ["विवरण बदलें", "तपशील बदला"],
    "Saved Unfinished Drafts": ["सहेजे गए अधूरे ड्राफ़्ट", "जतन केलेले अपूर्ण मसुदे"],
    "Pending Offline Submissions": ["लंबित ऑफ़लाइन शिकायतें", "प्रलंबित ऑफलाईन तक्रारी"],
    "Resume": ["जारी रखें", "पुढे सुरू करा"],
    "Delete": ["हटाएं", "हटवा"],
    "Mark read": ["पढ़ा हुआ चिह्नित करें", "वाचले म्हणून चिन्हांकित करा"],
    "You have no complaints yet.": ["आपकी अभी कोई शिकायत नहीं है।", "तुमची अजून कोणतीही तक्रार नाही."],
    "File your first one": ["अपनी पहली शिकायत दर्ज करें", "तुमची पहिली तक्रार नोंदवा"],

    // --- Placeholders ---
    "For example, Ward 4, near the bus stand": [
      "उदाहरण के लिए, वार्ड 4, बस स्टैंड के पास",
      "उदाहरणार्थ, प्रभाग 4, बस स्थानकाजवळ"
    ],
    "Enter the category or issue type (since it is not listed above)": [
      "श्रेणी या समस्या का प्रकार दर्ज करें",
      "श्रेणी किंवा समस्येचा प्रकार नोंदवा"
    ],
    "ID, summary, citizen, locality or dept": [
      "ID, सारांश, नागरिक, क्षेत्र या विभाग",
      "ID, सारांश, नागरिक, परिसर किंवा विभाग"
    ],
    "ID, summary or department": [
      "ID, सारांश या विभाग",
      "ID, सारांश किंवा विभाग"
    ],
    "Type your message...": ["अपना संदेश लिखें...", "तुमचा संदेश लिहा..."],

    // --- Complaint Detail, Filters & Officer Consoles ---
    "Close": ["बंद करें", "बंद करा"],
    "Refresh": ["रीफ़्रेश करें", "ताजे करा"],
    "Search": ["खोजें", "शोधा"],
    "Status": ["स्थिति", "स्थिती"],
    "Priority": ["प्राथमिकता", "प्राधान्य"],
    "Department": ["विभाग", "विभाग"],
    "Attention": ["ध्यान आवश्यक", "लक्ष आवश्यक"],
    "All": ["सभी", "सर्व"],
    "All departments": ["सभी विभाग", "सर्व विभाग"],
    "All talukas": ["सभी तालुके", "सर्व तालुके"],
    "Reset filters": ["फ़िल्टर रीसेट करें", "फिल्टर रीसेट करा"],
    "Needs human attention": ["मानव समीक्षा आवश्यक", "मानवी तपासणी आवश्यक"],
    "Awaiting citizen reply": ["नागरिक उत्तर की प्रतीक्षा", "नागरिकाच्या उत्तराची प्रतीक्षा"],
    "No citizen response": ["नागरिक का उत्तर नहीं", "नागरिकाचा प्रतिसाद नाही"],
    "Overdue (SLA)": ["अतिदेय (SLA)", "मुदतबाह्य (SLA)"],
    "Loading…": ["लोड हो रहा है…", "लोड होत आहे…"],
    "No complaints match your current filters.": [
      "आपके फ़िल्टर से मेल खाने वाली कोई शिकायत नहीं मिली।",
      "तुमच्या फिल्टरशी जुळणारी कोणतीही तक्रार आढळली नाही."
    ],
    "Show more": ["और दिखाएं", "आणखी दाखवा"],
    "Filed": ["दर्ज तिथि", "नोंदणी तारीख"],
    "Deadline": ["समय-सीमा", "मुदत"],
    "Policy Version": ["नीति संस्करण", "धोरण आवृत्ती"],
    "Escalation": ["एस्केलेशन", "वाढीव कार्यवाही"],
    "Resolution": ["समाधान", "निवारण"],
    "Suggested procedure": ["सुझाई गई प्रक्रिया", "सुचवलेली कार्यपद्धती"],
    "New status": ["नई स्थिति", "नवीन स्थिती"],
    "Resolution notes": ["समाधान टिप्पणी", "निवारण नोंदी"],
    "Save update": ["अपडेट सहेजें", "बदल जतन करा"],
    "Not solved? Tell us why": ["हल नहीं हुआ? कारण बताएं", "सुटले नाही का? कारण सांगा"],
    "Reopen complaint": ["शिकायत पुनः खोलें", "तक्रार पुन्हा उघडा"],
    "Follow-ups & Reminders": ["फ़ॉलो-अप और रिमाइंडर", "पाठपुरावा आणि स्मरणपत्रे"],
    "Field Verification (Before / After Photos)": [
      "क्षेत्रीय सत्यापन (पहले / बाद की फ़ोटो)",
      "क्षेत्रीय पडताळणी (आधी / नंतरचे फोटो)"
    ],
    "History": ["इतिहास", "इतिहास"],
    "Send follow-up": ["फ़ॉलो-अप भेजें", "पाठपुरावा पाठवा"],
    "Send reminder": ["रिमाइंडर भेजें", "स्मरणपत्र पाठवा"],
    "Escalate": ["एस्केलेट करें", "वरिष्ठांकडे पाठवा"],
    "Send reply": ["उत्तर भेजें", "उत्तर पाठवा"],
    "Reply to Officer": ["अधिकारी को उत्तर दें", "अधिकाऱ्याला उत्तर द्या"],

    // --- Officer Dashboards ---
    "Complaint queue": ["शिकायत कतार", "तक्रार रांग"],
    "All District Complaints": ["जिले की सभी शिकायतें", "जिल्ह्यातील सर्व तक्रारी"],
    "Department Complaints": ["विभाग की शिकायतें", "विभागातील तक्रारी"],
    "My Complaint Queue": ["मेरी शिकायत कतार", "माझी तक्रार रांग"],
    "Total Complaints": ["कुल शिकायतें", "एकूण तक्रारी"],
    "Open": ["खुली", "खुल्या"],
    "In Progress": ["प्रगति पर", "प्रगतीपथावर"],
    "Critical / High": ["गंभीर / उच्च", "गंभीर / उच्च"],
    "Needs Attention": ["ध्यान आवश्यक", "लक्ष आवश्यक"],
    "Awaiting Reply": ["उत्तर प्रतीक्षारत", "उत्तराची प्रतीक्षा"],
    "Resolved / Closed": ["हल / बंद", "सुटलेल्या / बंद"],
    "District Complaint Distribution": ["ज़िला शिकायत वितरण", "जिल्हा तक्रार वितरण"],
    "Department Status Summary": ["विभाग स्थिति सारांश", "विभाग स्थिती सारांश"],
    "Workload Progress": ["कार्य प्रगति", "कामाची प्रगती"],
    "Priority & SLA Snapshot": ["प्राथमिकता और SLA सारांश", "प्राधान्य आणि SLA सारांश"],
    "Breakdown by Department": ["विभागानुसार विवरण", "विभागनिहाय तपशील"],
    "Breakdown by Taluka": ["तालुकानुसार विवरण", "तालुकानिहाय तपशील"],
    "Complaints by Locality / Ward": ["क्षेत्र / वार्ड अनुसार शिकायतें", "परिसर / प्रभागनिहाय तक्रारी"],
    "Urgent & Overdue Complaints": ["अत्यावश्यक और अतिदेय शिकायतें", "तातडीच्या आणि मुदतबाह्य तक्रारी"],
    "Attention Required & Overdue Cases": ["ध्यान आवश्यक और अतिदेय मामले", "लक्ष आवश्यक आणि मुदतबाह्य प्रकरणे"],
    "Action Queue (Due Soon / High Priority)": ["कार्रवाई कतार (जल्द देय / उच्च प्राथमिकता)", "कार्यवाही रांग (तातडीचे / उच्च प्राधान्य)"],
    "Silent Citizens & Urgent Escalations": ["मौन नागरिक और अत्यावश्यक एस्केलेशन", "मौन नागरिक आणि तातडीचे एस्केलेशन"],
    "Run reminder sweep": ["रिमाइंडर जांच चलाएं", "स्मरणपत्र तपासणी चालवा"],
    "+ Invite Supervisor": ["+ पर्यवेक्षक आमंत्रित करें", "+ पर्यवेक्षक आमंत्रित करा"],
    "+ Invite Duty Officer": ["+ ड्यूटी अधिकारी आमंत्रित करें", "+ ड्युटी अधिकारी आमंत्रित करा"],
    "Dept Complaints": ["विभाग शिकायतें", "विभाग तक्रारी"],
    "Open My Queue": ["मेरी कतार खोलें", "माझी रांग उघडा"],
    "Assigned Tasks": ["सौंपे गए कार्य", "दिलेली कामे"],
    "Officer Profile & Permissions": ["अधिकारी प्रोफ़ाइल और अनुमतियाँ", "अधिकारी प्रोफाइल आणि परवानग्या"],
    "Account Information": ["खाता जानकारी", "खाते माहिती"],
    "Authorized Capabilities": ["अधिकृत क्षमताएँ", "अधिकृत कार्ये"],
    "Activate Another Invite": ["अन्य निमंत्रण सक्रिय करें", "दुसरे आमंत्रण सक्रिय करा"],
    "Tasks & Hand-off Loops": ["कार्य एवं हैंड-ऑफ लूप", "कामे आणि हँड-ऑफ लूप"],
    "District Recurring Hotspots": ["ज़िले के बार-बार होने वाले हॉटस्पॉट", "जिल्ह्यातील वारंवारचे हॉटस्पॉट"],
    "Recurring Hotspots": ["बार-बार होने वाले हॉटस्पॉट", "वारंवारचे हॉटस्पॉट"],

    // --- Staff Invitation & Activation ---
    "Open Invitation Activation Page": ["निमंत्रण सक्रियण पृष्ठ खोलें", "आमंत्रण सक्रियण पृष्ठ उघडा"],
    "Activate Staff Account": ["स्टाफ खाता सक्रिय करें", "कर्मचारी खाते सक्रिय करा"],
    "Activate My Account": ["मेरा खाता सक्रिय करें", "माझे खाते सक्रिय करा"],
    "Send Supervisor Invitation": ["पर्यवेक्षक निमंत्रण भेजें", "पर्यवेक्षक आमंत्रण पाठवा"],
    "Send Duty Officer Invitation": ["ड्यूटी अधिकारी निमंत्रण भेजें", "ड्युटी अधिकारी आमंत्रण पाठवा"],
    "Deactivate Account": ["खाता निष्क्रिय करें", "खाते निष्क्रिय करा"],
    "Invitations Tracker (Live Status)": ["निमंत्रण ट्रैकर (लाइव स्थिति)", "आमंत्रण ट्रॅकर (थेट स्थिती)"],
    "Generate Secret": ["सीक्रेट बनाएं", "सिक्रेट तयार करा"],
    "Copy": ["कॉपी करें", "कॉपी करा"],
    "Copy Activation Link": ["सक्रियण लिंक कॉपी करें", "सक्रियण लिंक कॉपी करा"],
    "Copy Full Message": ["पूरा संदेश कॉपी करें", "पूर्ण संदेश कॉपी करा"],
    "Share on WhatsApp": ["WhatsApp पर साझा करें", "WhatsApp वर शेअर करा"],
    "Open Email app": ["ईमेल ऐप खोलें", "ईमेल ॲप उघडा"],
    "Open Here": ["यहाँ खोलें", "येथे उघडा"],
    "Resend": ["फिर भेजें", "पुन्हा पाठवा"],
    "Revoke": ["रद्द करें", "रद्द करा"],
    "← Back to Sign in": ["← साइन इन पर वापस जाएं", "← साइन इनवर परत जा"],
    "← Back": ["← वापस", "← मागे"],

    // --- Password / PIN Pages ---
    "Forgot / Reset Password or PIN": ["पासवर्ड या पिन भूल गए / रीसेट करें", "पासवर्ड किंवा पिन विसरलात / रीसेट करा"],
    "Generate Reset Token": ["रीसेट टोकन बनाएं", "रीसेट टोकन तयार करा"],
    "Set New Password / PIN": ["नया पासवर्ड / पिन सेट करें", "नवीन पासवर्ड / पिन सेट करा"],
    "Reset Password / PIN": ["पासवर्ड / पिन रीसेट करें", "पासवर्ड / पिन रीसेट करा"],
    "Change 4-digit PIN": ["4-अंकीय पिन बदलें", "4-अंकी पिन बदला"],
    "Update PIN": ["पिन अपडेट करें", "पिन अपडेट करा"],
    "Update Password": ["पासवर्ड अपडेट करें", "पासवर्ड अपडेट करा"],
    "Go to Sign in": ["साइन इन पर जाएं", "साइन इनवर जा"],

    // --- Chatbot & Misc ---
    "AI Assistant": ["AI सहायक", "AI सहाय्यक"],
    "Online": ["ऑनलाइन", "ऑनलाइन"],
    "Senior Officer": ["वरिष्ठ अधिकारी", "वरिष्ठ अधिकारी"],
    "Supervisor": ["पर्यवेक्षक", "पर्यवेक्षक"],
    "Duty Officer": ["ड्यूटी अधिकारी", "ड्युटी अधिकारी"],
    "Admin": ["प्रशासक", "प्रशासक"],
    "Resolved": ["हल हुई", "सुटलेली"],
    "Closed": ["बंद", "बंद"],
    "Human review": ["मानव समीक्षा", "मानवी तपासणी"],
    "Submitted successfully": ["सफलतापूर्वक जमा", "यशस्वीरित्या सादर"],
    "Not set": ["सेट नहीं", "सेट नाही"],
    "Please wait…": ["कृपया प्रतीक्षा करें…", "कृपया प्रतीक्षा करा…"],
    "Critical": ["गंभीर", "गंभीर"],
    "High": ["उच्च", "उच्च"],
    "Medium": ["मध्यम", "मध्यम"],
    "Low": ["निम्न", "कमी"],
    "ACTIVE": ["सक्रिय", "सक्रिय"],
    "DISABLED": ["निष्क्रिय", "निष्क्रिय"],
    "PENDING": ["लंबित", "प्रलंबित"],
    "ACCEPTED": ["स्वीकृत", "स्वीकृत"],
    "REVOKED": ["रद्द", "रद्द"],
    "EXPIRED": ["समाप्त", "मुदत संपलेली"],

    // --- Additional Citizen Instructions, Statuses & Messages ---
    "Not synced yet": ["अभी तक सिंक नहीं हुआ", "अजून सिंक झालेले नाही"],
    "Last sync:": ["अंतिम सिंक:", "शेवटचे सिंक:"],
    "Waiting for internet": ["इंटरनेट की प्रतीक्षा", "इंटरनेटची प्रतीक्षा"],
    "Submission pending": ["जमा होना लंबित", "सादर करणे प्रलंबित"],
    "Submitting": ["जमा हो रहा है", "सादर होत आहे"],
    "These reports have NOT reached the server yet. They will retry safely with their original idempotency key.": [
      "ये रिपोर्ट अभी सर्वर तक नहीं पहुँची हैं। ये अपनी मूल आइडेंपोटेंसी कुंजी के साथ सुरक्षित रूप से पुनः प्रयास करेंगी।",
      "ह्या तक्रारी अजून सर्व्हरपर्यंत पोहोचलेल्या नाहीत. त्या त्यांच्या मूळ आयडेम्पोटन्सी कीसह सुरक्षितपणे पुन्हा प्रयत्न करतील."
    ],
    "Awaiting citizen response": ["नागरिक के उत्तर की प्रतीक्षा", "नागरिकाच्या उत्तराची प्रतीक्षा"],
    "No follow-up messages yet.": ["अभी कोई फ़ॉलो-अप संदेश नहीं है।", "अजून कोणतेही पाठपुरावा संदेश नाहीत."],
    "No activity recorded yet.": ["अभी तक कोई गतिविधि दर्ज नहीं की गई है।", "अजून कोणतीही नोंद नाही."],
    "Draft saved.": ["ड्राफ़्ट सहेजा गया।", "मसुदा जतन केला."],
    "Draft deleted.": ["ड्राफ़्ट हटाया गया।", "मसुदा हटवला."],
    "Complaint deleted.": ["शिकायत हटाई गई।", "तक्रार हटवली."],
    "Complaint reopened.": ["शिकायत पुनः खोली गई।", "तक्रार पुन्हा उघडली."],
    "Reply sent.": ["उत्तर भेजा गया।", "उत्तर पाठवले."],
    "Please enter your complaint first.": ["कृपया पहले अपनी शिकायत दर्ज करें।", "कृपया आधी तुमची तक्रार लिहा."],
    "Still unable to reach the server. Pending submissions remain saved.": [
      "अभी भी सर्वर से संपर्क नहीं हो पा रहा है। लंबित शिकायतें सुरक्षित रूप से सहेजी गई हैं।",
      "अजूनही सर्व्हरशी संपर्क होऊ शकत नाही. प्रलंबित तक्रारी सुरक्षितपणे जतन केलेल्या आहेत."
    ],
    "Still waiting for connection. Saved safely in offline queue.": [
      "अभी भी कनेक्शन की प्रतीक्षा है। ऑफ़लाइन कतार में सुरक्षित रूप से सहेजा गया।",
      "अजूनही कनेक्शनची प्रतीक्षा आहे. ऑफलाईन रांगेत सुरक्षितपणे जतन केले."
    ],
    "Internet restored — pending grievance(s) submitted successfully!": [
      "इंटरनेट बहाल हो गया — लंबित शिकायतें सफलतापूर्वक जमा हो गईं!",
      "इंटरनेट पुन्हा सुरू झाले — प्रलंबित तक्रारी यशस्वीरित्या सादर झाल्या!"
    ],
    "Could not use the microphone. Allow access and open the site on localhost or HTTPS.": [
      "माइक्रोफ़ोन का उपयोग नहीं हो सका। अनुमति दें और साइट को localhost या HTTPS पर खोलें।",
      "मायक्रोफोन वापरता आला नाही. परवानगी द्या आणि साईट localhost किंवा HTTPS वर उघडा."
    ],
    "You are offline. Your grievance has NOT been submitted yet — it is saved in IndexedDB and will auto-retry when internet returns.": [
      "आप ऑफ़लाइन हैं। आपकी शिकायत अभी जमा नहीं हुई है — यह सुरक्षित रूप से सहेजी गई है और इंटरनेट आने पर अपने-आप जमा होगी।",
      "तुम्ही ऑफलाईन आहात. तुमची तक्रार अजून सादर झालेली नाही — ती सुरक्षितपणे जतन केली आहे आणि इंटरनेट आल्यावर आपोआप सादर होईल."
    ],
    "You appear to be offline or the server is unreachable. Your grievance has NOT reached the server yet and is queued locally.": [
      "आप ऑफ़लाइन हैं या सर्वर उपलब्ध नहीं है। आपकी शिकायत अभी सर्वर तक नहीं पहुँची है और स्थानीय रूप से कतार में रखी गई है।",
      "तुम्ही ऑफलाईन आहात किंवा सर्व्हर उपलब्ध नाही. तुमची तक्रार अजून सर्व्हरपर्यंत पोहोचलेली नाही आणि स्थानिक रांगेत ठेवली आहे."
    ],
    "Connection lost while submitting. Saved locally with your idempotency key — retrying will NOT create a duplicate.": [
      "जमा करते समय कनेक्शन टूट गया। सुरक्षित रूप से स्थानीय रूप में सहेजा गया — पुनः प्रयास करने पर डुप्लिकेट नहीं बनेगा।",
      "सादर करताना कनेक्शन तुटले. स्थानिकरीत्या सुरक्षित जतन केले — पुन्हा प्रयत्न केल्यास डुप्लिकेट तयार होणार नाही."
    ],
    "HIGH priority": ["उच्च प्राथमिकता", "उच्च प्राधान्य"],
    "CRITICAL priority": ["गंभीर प्राथमिकता", "गंभीर प्राधान्य"],
    "MEDIUM priority": ["मध्यम प्राथमिकता", "मध्यम प्राधान्य"],
    "LOW priority": ["निम्न प्राथमिकता", "कमी प्राधान्य"],
    "High priority": ["उच्च प्राथमिकता", "उच्च प्राधान्य"],
    "Critical priority": ["गंभीर प्राथमिकता", "गंभीर प्राधान्य"],
    "Medium priority": ["मध्यम प्राथमिकता", "मध्यम प्राधान्य"],
    "Low priority": ["निम्न प्राथमिकता", "कमी प्राधान्य"],
    "Response requested": ["उत्तर अपेक्षित", "उत्तर आवश्यक"],
    "Share requested details": ["मांगा गया विवरण साझा करें", "मागितलेला तपशील लिहा"],
    "PIN changed successfully.": ["पिन सफलतापूर्वक बदला गया।", "पिन यशस्वीरित्या बदलला."],
    "Password changed successfully.": ["पासवर्ड सफलतापूर्वक बदला गया।", "पासवर्ड यशस्वीरित्या बदलला."],
    "PIN updated successfully!": ["पिन सफलतापूर्वक अपडेट हुआ!", "पिन यशस्वीरित्या अपडेट झाला!"],
    "Password updated successfully!": ["पासवर्ड सफलतापूर्वक अपडेट हुआ!", "पासवर्ड यशस्वीरित्या अपडेट झाला!"],
    "Your session has been refreshed and other devices have been signed out.": [
      "आपका सत्र ताज़ा कर दिया गया है और अन्य उपकरण साइन आउट कर दिए गए हैं।",
      "तुमचे सत्र ताजे केले गेले आहे आणि इतर डिव्हाइसेस साइन आउट झाले आहेत."
    ],
    "Current 4-digit PIN": ["वर्तमान 4-अंकीय पिन", "सध्याचा 4-अंकी पिन"],
    "New 4-digit PIN": ["नया 4-अंकीय पिन", "नवीन 4-अंकी पिन"],
    "Confirm New 4-digit PIN": ["नए 4-अंकीय पिन की पुष्टि करें", "नवीन 4-अंकी पिनची खात्री करा"],
    "Clear chat": ["चैट साफ़ करें", "चॅट साफ करा"],
    "Minimize": ["छोटा करें", "लहान करा"],
    "Send": ["भेजें", "पाठवा"],
    "What is the status of my complaint?": ["मेरी शिकायत की स्थिति क्या है?", "माझ्या तक्रारीची स्थिती काय आहे?"],
    "How do I file a complaint?": ["मैं शिकायत कैसे दर्ज करूँ?", "मी तक्रार कशी नोंदवू?"],
    "Ask me anything about Sukrut...": ["सुकृत के बारे में कुछ भी पूछें...", "सुकृतबद्दल काहीही विचारा..."],
    "Select an option": ["एक विकल्प चुनें", "एक पर्याय निवडा"],
    "Choose a category": ["एक श्रेणी चुनें", "एक श्रेणी निवडा"],

    // --- Departments (instant 0ms translation) ---
    "Water Operations Cell": ["जल संचालन प्रकोष्ठ", "पाणी व्यवस्थापन कक्ष"],
    "Water Supply Department": ["जल आपूर्ति विभाग", "पाणी पुरवठा विभाग"],
    "Public Works Department": ["लोक निर्माण विभाग", "सार्वजनिक बांधकाम विभाग"],
    "Sanitation Department": ["स्वच्छता विभाग", "स्वच्छता विभाग"],
    "Public Health Department": ["लोक स्वास्थ्य विभाग", "सार्वजनिक आरोग्य विभाग"],
    "Electricity Distribution Department": ["विद्युत वितरण विभाग", "वीज वितरण विभाग"],
    "Revenue Department": ["राजस्व विभाग", "महसूल विभाग"],
    "Rural Development Department": ["ग्रामीण विकास विभाग", "ग्रामीण विकास विभाग"],
    "Municipal Administration": ["नगर प्रशासन", "नगरपालिका प्रशासन"],
    "Women and Child Development Department": ["महिला एवं बाल विकास विभाग", "महिला व बाल विकास विभाग"],
    "Social Justice Department": ["सामाजिक न्याय विभाग", "सामाजिक न्याय विभाग"],
    "Education Department": ["शिक्षा विभाग", "शिक्षण विभाग"],
    "Transport Department": ["परिवहन विभाग", "परिवहन विभाग"],
    "Agriculture Department": ["कृषि विभाग", "कृषी विभाग"],
    "Animal Husbandry Department": ["पशुपालन विभाग", "पशुसंवर्धन विभाग"],
    "Food and Civil Supplies Department": ["खाद्य एवं नागरिक आपूर्ति विभाग", "अन्न व नागरी पुरवठा विभाग"],
    "Police / Public Safety Liaison": ["पुलिस / जन सुरक्षा संपर्क", "पोलीस / सार्वजनिक सुरक्षा कक्ष"],
    "District Women Support Cell": ["ज़िला महिला सहायता प्रकोष्ठ", "जिल्हा महिला सहाय्य कक्ष"],
    "District Child Protection Unit": ["ज़िला बाल संरक्षण इकाई", "जिल्हा बाल संरक्षण कक्ष"],
    "Disaster Management Cell": ["आपदा प्रबंधन प्रकोष्ठ", "आपत्ती व्यवस्थापन कक्ष"],
    "District Grievance Coordination Cell": ["ज़िला शिकायत समन्वय प्रकोष्ठ", "जिल्हा तक्रार समन्वय कक्ष"],
    "Other Office / Cell": ["अन्य कार्यालय / प्रकोष्ठ", "इतर कार्यालय / कक्ष"]
  };

  // Dynamic patterns for strings containing numbers/names
  const PATTERNS = [
    [/^Namaste, (.+)$/, (m, lang) => lang === "hi" ? `नमस्ते, ${m[1]}` : `नमस्कार, ${m[1]}`],
    [/^Showing (\d+) of (\d+) complaint\(s\)$/, (m, lang) => lang === "hi" ? `${m[2]} में से ${m[1]} शिकायतें दिख रही हैं` : `${m[2]} पैकी ${m[1]} तक्रारी दिसत आहेत`],
    [/^Overdue by (\d+) h$/, (m, lang) => lang === "hi" ? `${m[1]} घंटे अतिदेय` : `${m[1]} तास मुदतबाह्य`],
    [/^(\d+) h left$/, (m, lang) => lang === "hi" ? `${m[1]} घंटे शेष` : `${m[1]} तास शिल्लक`],
    [/^(\d+) overdue$/, (m, lang) => lang === "hi" ? `${m[1]} अतिदेय` : `${m[1]} मुदतबाह्य`],
    [/^(\d+) other report\(s\) of this type in your taluka$/, (m, lang) => lang === "hi" ? `आपके तालुके में इस प्रकार की ${m[1]} अन्य रिपोर्ट` : `तुमच्या तालुक्यात या प्रकारच्या ${m[1]} इतर तक्रारी`],
    [/^Show more \((\d+) left\)$/, (m, lang) => lang === "hi" ? `और दिखाएं (${m[1]} शेष)` : `आणखी दाखवा (${m[1]} शिल्लक)`],
    [/^Live totals from this website\. (\d+) of these are sample records from the project data\.$/, (m, lang) => lang === "hi" ? `इस वेबसाइट के लाइव आँकड़े। इनमें से ${m[1]} प्रोजेक्ट डेटा के नमूना रिकॉर्ड हैं।` : `या वेबसाइटवरील थेट आकडेवारी. यापैकी ${m[1]} नमुना नोंदी आहेत.`],
    [/^Saved Unfinished Drafts \((\d+)\)$/, (m, lang) => lang === "hi" ? `सहेजे गए अधूरे ड्राफ़्ट (${m[1]})` : `जतन केलेले अपूर्ण मसुदे (${m[1]})`],
    [/^Pending Offline Submissions \((\d+)\)$/, (m, lang) => lang === "hi" ? `लंबित ऑफ़लाइन शिकायतें (${m[1]})` : `प्रलंबित ऑफलाईन तक्रारी (${m[1]})`],
    [/^Follow-ups & Reminders \((\d+) unread\)$/, (m, lang) => lang === "hi" ? `फ़ॉलो-अप और रिमाइंडर (${m[1]} अपठित)` : `पाठपुरावा आणि स्मरणपत्रे (${m[1]} न वाचलेले)`],
    [/^Retry pending \((\d+)\)$/, (m, lang) => lang === "hi" ? `लंबित पुनः प्रयास करें (${m[1]})` : `प्रलंबित पुन्हा प्रयत्न करा (${m[1]})`],
    [/^Draft saved • (.+)$/, (m, lang) => lang === "hi" ? `ड्राफ़्ट सहेजा गया • ${m[1]}` : `मसुदा जतन • ${m[1]}`],
    [/^Resumed draft • saved (.+)$/, (m, lang) => lang === "hi" ? `ड्राफ़्ट पुनः खोला गया • ${m[1]}` : `मसुदा पुन्हा उघडला • ${m[1]}`],
    [/^Reports in this cluster: (.+)$/, (m, lang) => lang === "hi" ? `इस समूह में रिपोर्ट: ${m[1]}` : `या गटातील तक्रारी: ${m[1]}`],
    [/^Complaint (\S+) submitted successfully\.?(.*)$/, (m, lang) => lang === "hi" ? `शिकायत ${m[1]} सफलतापूर्वक जमा हो गई।${m[2]}` : `तक्रार ${m[1]} यशस्वीरित्या सादर झाली.${m[2]}`],
    [/^Complaint (\S+) submitted\.?(.*)$/, (m, lang) => lang === "hi" ? `शिकायत ${m[1]} जमा की गई।${m[2]}` : `तक्रार ${m[1]} सादर झाली.${m[2]}`],
    [/^Synced (\d+) pending grievance\(s\) successfully\.$/, (m, lang) => lang === "hi" ? `${m[1]} लंबित शिकायतें सफलतापूर्वक सिंक हुईं।` : `${m[1]} प्रलंबित तक्रारी यशस्वीरित्या सिंक झाल्या.`],
    [/^Attached for draft: (.+)$/, (m, lang) => lang === "hi" ? `ड्राफ़्ट के लिए संलग्न: ${m[1]}` : `मसुद्यासाठी जोडले: ${m[1]}`],
    [/^Active (Supervisors|Duty Officers) \(Accepted\)$/, (m, lang) => lang === "hi" ? `सक्रिय ${m[1] === "Supervisors" ? "पर्यवेक्षक" : "ड्यूटी अधिकारी"} (स्वीकृत)` : `सक्रिय ${m[1] === "Supervisors" ? "पर्यवेक्षक" : "ड्युटी अधिकारी"} (स्वीकृत)`],
    [/^(\d+) officer\(s\)$/, (m, lang) => lang === "hi" ? `${m[1]} अधिकारी` : `${m[1]} अधिकारी`],
    [/^(\d+) record\(s\)$/, (m, lang) => lang === "hi" ? `${m[1]} रिकॉर्ड` : `${m[1]} नोंदी`],
    [/^Last sync: (.+)$/, (m, lang) => lang === "hi" ? `अंतिम सिंक: ${m[1]}` : `शेवटचे सिंक: ${m[1]}`]
  ];

  const textOrig = new WeakMap();
  const textLast = new WeakMap();
  const attrOrig = new WeakMap();
  const attrLast = new WeakMap();
  let applying = false;
  let rafId = null;

  function isCitizenLoggedIn() {
    try {
      const u = JSON.parse(sessionStorage.getItem("user"));
      return Boolean(u && u.access_token && u.role === "CITIZEN");
    } catch {
      return false;
    }
  }

  function getSavedLang() {
    try {
      const v = localStorage.getItem(STORAGE_KEY);
      return SUPPORTED.includes(v) ? v : "en";
    } catch {
      return "en";
    }
  }

  function getLang() {
    return isCitizenLoggedIn() ? getSavedLang() : "en";
  }

  // --- Real-time dynamic translation cache & queue (Citizen-only fallback) ---
  // Static DICT & PATTERNS translate instantly (0ms, offline).
  // Any dynamic instructions/messages not in DICT (API messages, category names,
  // missing-field questions, AI summaries, chatbot replies, etc.) are translated
  // automatically via the free translation endpoint and cached in localStorage.
  const TR_CACHE_KEY = "sukrut_tr_cache_v1";
  let trCache = {};
  try { trCache = JSON.parse(localStorage.getItem(TR_CACHE_KEY) || "{}") || {}; } catch { trCache = {}; }
  let trSaveTimer = null;
  const inflight = new Set();
  const pendingNodes = new Map(); // cacheKey -> Set<Text>
  const batchQueue = new Map();   // lang -> Map<core, ck>
  let batchTimer = null;

  function cacheKey(lang, text) {
    return `${lang}\n${text}`;
  }

  function applyTranslationToNodes(lang, ck, translated) {
    if (getLang() !== lang) return;
    const nodes = pendingNodes.get(ck);
    if (!nodes) return;
    applying = true;
    try {
      nodes.forEach(node => {
        if (!node.isConnected) return;
        const orig = textOrig.get(node) || node.nodeValue || "";
        const m = orig.match(/^(\s*)([\s\S]*?)(\s*)$/);
        const next = m ? (m[1] + translated + m[3]) : translated;
        node.nodeValue = next;
        textLast.set(node, next);
      });
    } finally {
      applying = false;
    }
    pendingNodes.delete(ck);
  }

  async function flushTranslationBatch() {
    batchTimer = null;
    const entries = [...batchQueue.entries()];
    batchQueue.clear();
    for (const [lang, itemMap] of entries) {
      if (getLang() !== lang || !itemMap.size) continue;
      const items = [...itemMap.entries()];
      for (let i = 0; i < items.length; i += 40) {
        const chunk = items.slice(i, i + 40);
        const texts = chunk.map(([core]) => core);
        let translations = null;
        try {
          if (typeof api !== "undefined" && typeof api.translateBatch === "function") {
            const res = await api.translateBatch(lang, texts);
            if (Array.isArray(res?.translations) && res.translations.length === texts.length) {
              translations = res.translations;
            }
          }
        } catch {
          // Backend route unavailable — fall back to direct Google Translate below
        }
        if (!translations) {
          translations = await Promise.all(texts.map(async core => {
            try {
              const url = `https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=${encodeURIComponent(lang)}&dt=t&q=${encodeURIComponent(core)}`;
              const res = await fetch(url);
              if (!res.ok) return null;
              const data = await res.json();
              return Array.isArray(data?.[0])
                ? data[0].map(part => (Array.isArray(part) ? part[0] : "")).join("").trim()
                : null;
            } catch {
              return null;
            }
          }));
        }
        chunk.forEach(([core, ck], idx) => {
          inflight.delete(ck);
          const tr = translations[idx];
          if (tr && typeof tr === "string" && tr.trim()) {
            const val = tr.trim();
            trCache[ck] = val;
            applyTranslationToNodes(lang, ck, val);
          } else {
            pendingNodes.delete(ck);
          }
        });
        saveTrCache();
      }
    }
  }

  function queueDynamicTranslation(lang, core, ck, node) {
    if (!pendingNodes.has(ck)) pendingNodes.set(ck, new Set());
    pendingNodes.get(ck).add(node);
    if (inflight.has(ck)) return;
    inflight.add(ck);
    if (!batchQueue.has(lang)) batchQueue.set(lang, new Map());
    batchQueue.get(lang).set(core, ck);
    if (batchTimer === null) {
      batchTimer = setTimeout(flushTranslationBatch, 60);
    }
  }

  function saveTrCache() {
    clearTimeout(trSaveTimer);
    trSaveTimer = setTimeout(() => {
      try {
        const keys = Object.keys(trCache);
        if (keys.length > 600) {
          keys.slice(0, keys.length - 600).forEach(k => delete trCache[k]);
        }
        localStorage.setItem(TR_CACHE_KEY, JSON.stringify(trCache));
      } catch { }
    }, 600);
  }

  function shouldAutoTranslate(text) {
    if (!text || text.length < 2 || text.length > 500) return false;
    if (!/[A-Za-z]{2,}/.test(text)) return false;
    if (/^(GRV|INV|TASK|HS|EV|ATT)-[\w-]+$/i.test(text)) return false;
    if (/^https?:\/\//i.test(text)) return false;
    if (/^[\w.+-]+@[\w-]+\.[\w.-]+$/.test(text)) return false;
    if (/^(Sukrut|AI|OTP|MFA|SLA|PDF|PNG|JPG|WEBP|ID|PIN)$/i.test(text)) return false;
    return true;
  }

  function translateSegment(core, lang) {
    if (!core || lang === "en") return core;
    const entry = DICT[core];
    if (entry) return lang === "hi" ? entry[0] : entry[1];
    for (const [re, fn] of PATTERNS) {
      const m = core.match(re);
      if (m) return fn(m, lang);
    }
    const ck = cacheKey(lang, core);
    if (ck in trCache) return trCache[ck];
    return core;
  }

  function translate(raw, lang = getLang()) {
    if (!raw || lang === "en") return raw;
    const match = raw.match(/^(\s*)([\s\S]*?)(\s*)$/);
    if (!match) return raw;
    const [, lead, core, trail] = match;
    if (!core) return raw;

    const whole = translateSegment(core, lang);
    if (whole !== core) return lead + whole + trail;

    // Split bullet-delimited metadata like "GRV-2026-0026 • Water Operations Cell"
    if (core.includes(" • ")) {
      const parts = core.split(" • ");
      const mapped = parts.map(p => translateSegment(p.trim(), lang));
      const joined = mapped.join(" • ");
      if (joined !== core) return lead + joined + trail;
    }
    return raw;
  }

  function isSkippedElement(el) {
    if (!el || el.nodeType !== 1) return true;
    const tag = el.tagName;
    if (tag === "SCRIPT" || tag === "STYLE" || tag === "CODE" || tag === "PRE" || tag === "TEXTAREA" || tag === "SVG" || tag === "PATH") {
      return true;
    }
    if (el.id === "langSelect" || el.closest?.("#langSelect")) return true;
    return false;
  }

  function translateNode(node, lang) {
    if (node.nodeType === 3) {
      const parent = node.parentElement;
      if (!parent || isSkippedElement(parent)) return;
      const cur = node.nodeValue;
      if (!textOrig.has(node) || (textLast.has(node) && cur !== textLast.get(node))) {
        textOrig.set(node, cur);
      }
      const orig = textOrig.get(node);
      const next = lang === "en" ? orig : translate(orig, lang);
      if (node.nodeValue !== next) node.nodeValue = next;
      textLast.set(node, next);

      if (lang !== "en" && /[A-Za-z]{3,}/.test(next)) {
        const m = orig.match(/^(\s*)([\s\S]*?)(\s*)$/);
        const core = m ? m[2] : "";
        if (shouldAutoTranslate(core) && next === orig) {
          const ck = cacheKey(lang, core);
          if (!(ck in trCache)) {
            queueDynamicTranslation(lang, core, ck, node);
          }
        }
      }
      return;
    }
    if (node.nodeType !== 1) return;
    if (isSkippedElement(node)) return;

    // Preserve attributes & detect dynamic JS updates
    const attrs = ["placeholder", "title", "aria-label"];
    let savedAttrs = attrOrig.get(node);
    let lastAttrs = attrLast.get(node);
    if (!savedAttrs) {
      savedAttrs = {};
      attrOrig.set(node, savedAttrs);
    }
    if (!lastAttrs) {
      lastAttrs = {};
      attrLast.set(node, lastAttrs);
    }
    for (const a of attrs) {
      if (node.hasAttribute(a)) {
        const curAttr = node.getAttribute(a);
        if (!(a in savedAttrs) || (a in lastAttrs && curAttr !== lastAttrs[a])) {
          savedAttrs[a] = curAttr;
        }
        const orig = savedAttrs[a];
        const next = lang === "en" ? orig : translate(orig, lang);
        if (node.getAttribute(a) !== next) node.setAttribute(a, next);
        lastAttrs[a] = next;
      }
    }

    // Preserve <select> value while translating child <option> labels
    const isSelect = node.tagName === "SELECT";
    const savedVal = isSelect ? node.value : null;
    for (let child = node.firstChild; child; child = child.nextSibling) {
      translateNode(child, lang);
    }
    if (isSelect && savedVal !== null && node.value !== savedVal) {
      node.value = savedVal;
    }
  }

  function apply(root = document.body) {
    if (applying || !root) return;
    applying = true;
    try {
      const lang = getLang();
      document.documentElement.lang = lang;
      document.title = lang === "en" ? "Sukrut | Grievance redressal" : translate("Sukrut | Grievance redressal", lang);
      translateNode(root, lang);
    } finally {
      applying = false;
    }
  }

  function setLang(lang, { notify = true } = {}) {
    const next = SUPPORTED.includes(lang) ? lang : "en";
    try { localStorage.setItem(STORAGE_KEY, next); } catch { }
    document.documentElement.lang = next;
    const sel = document.getElementById("langSelect");
    if (sel && sel.value !== next) sel.value = next;
    apply(document.body);
    if (notify) {
      dispatchEvent(new CustomEvent("sukrut:langchange", { detail: { lang: getLang() } }));
    }
  }

  function syncForRole() {
    mountHeaderDropdown();
    const wrap = document.getElementById("langSwitchWrap");
    const sel = document.getElementById("langSelect");
    const allowed = isCitizenLoggedIn();
    if (wrap) wrap.hidden = !allowed;
    const effective = getLang();
    if (sel && sel.value !== effective) sel.value = effective;
    apply(document.body);
  }

  function mountHeaderDropdown() {
    const header = document.querySelector("header.top");
    if (!header || document.getElementById("langSwitchWrap")) return;
    const wrap = document.createElement("div");
    wrap.id = "langSwitchWrap";
    wrap.className = "lang-switch";
    wrap.hidden = !isCitizenLoggedIn();
    wrap.innerHTML = `<label class="sr-only" for="langSelect">UI Language</label>
      <span class="lang-ico" aria-hidden="true">🌐</span>
      <select id="langSelect" aria-label="Select UI language">
        <option value="en">English</option>
        <option value="hi">हिन्दी</option>
        <option value="mr">मराठी</option>
      </select>`;
    // Keep the language selector neatly pinned on the right edge of the header bar
    header.appendChild(wrap);

    const sel = document.getElementById("langSelect");
    sel.value = getLang();
    sel.addEventListener("change", () => setLang(sel.value, { notify: true }));
  }

  function scheduleApply() {
    if (applying || getLang() === "en") return;
    if (rafId !== null) cancelAnimationFrame(rafId);
    rafId = requestAnimationFrame(() => {
      rafId = null;
      apply(document.body);
    });
  }

  function init() {
    syncForRole();
    if (typeof MutationObserver !== "undefined") {
      new MutationObserver(scheduleApply).observe(document.body, {
        childList: true,
        subtree: true,
        characterData: true,
        attributes: true,
        attributeFilter: ["placeholder", "title", "aria-label"]
      });
    }
  }

  window.SukrutI18n = { getLang, setLang, t: translate, apply, syncForRole, mountHeaderDropdown };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
