"""Assistant vocal de CGIS : Kpanlingan écoute et parle, sans Internet.

- ``commands`` : transforme une phrase française en ordre CGIS (aucune bibliothèque vocale) ;
- ``models`` : où sont rangés les modèles vocaux (hors de Git) ;
- ``settings`` : préférences (voix, volume, vitesse, prénom…) ;
- ``greeting`` : message de bienvenue selon l'heure ;
- ``audio``, ``stt``, ``tts`` : micro, reconnaissance et synthèse vocales.

Les bibliothèques vocales (vosk, sounddevice, piper-tts, pyttsx3, faster-whisper)
sont facultatives : elles sont importées seulement au moment de s'en servir, et
leur absence donne un message clair, jamais un plantage.
"""
