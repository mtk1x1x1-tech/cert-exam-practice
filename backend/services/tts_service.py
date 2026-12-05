#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TTS 語音合成模組 — 各引擎的實際合成邏輯
"""
import json, os, base64, tempfile
import requests

def synthesize_edge_tts(text, lang, service_config):
    """Microsoft Edge TTS合成"""
    try:
        import asyncio
        import edge_tts
        
        text = text.strip()
        if not text:
            print("[ERROR] Edge TTS: 文本為空")
            return None
        
        if len(text) > 1000:
            text = text[:1000] + "..."
        
        voice_map = {
            'zh': 'zh-TW-HsiaoChenNeural',
            'en': 'en-US-AriaNeural'
        }
        
        voice = voice_map.get(lang, voice_map['zh'])
        print(f"[INFO] Edge TTS使用語音: {voice}, 文本長度: {len(text)}")
        
        async def _synthesize():
            try:
                communicate = edge_tts.Communicate(text, voice)
                audio_data = b""
                
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        audio_data += chunk["data"]
                
                if not audio_data:
                    print("[ERROR] Edge TTS: 未收到音頻數據")
                    return None
                    
                print(f"[INFO] Edge TTS合成成功，音頻大小: {len(audio_data)} bytes")
                return audio_data
                
            except Exception as e:
                print(f"[ERROR] Edge TTS異步合成錯誤: {e}")
                return None
        
        try:
            loop = asyncio.get_running_loop()
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as executor:
                future = executor.submit(asyncio.run, _synthesize())
                return future.result(timeout=30)
        except RuntimeError:
            try:
                return asyncio.run(_synthesize())
            except Exception as e:
                print(f"[ERROR] Edge TTS事件循環錯誤: {e}")
                return None
        
    except ImportError:
        print("[ERROR] edge-tts 模組未安裝，請執行: pip install edge-tts")
        return None
    except Exception as e:
        print(f"[ERROR] Edge TTS錯誤: {e}")
        return None

def synthesize_google_tts(text, lang, service_config):
    """Google Cloud TTS合成"""
    try:
        from google.cloud import texttospeech
        
        api_key = service_config.get('api_key')
        if not api_key:
            raise Exception("Google TTS API密鑰未設置")
        
        text = text.strip()
        if not text:
            print("[ERROR] Google TTS: 文本為空")
            return None
        
        if len(text) > 5000:
            text = text[:5000] + "..."
        
        print(f"[INFO] Google TTS使用語音: {service_config['voices'].get(lang)}, 文本長度: {len(text)}")
        
        if api_key.startswith('{'):
            try:
                credentials_info = json.loads(api_key)
                with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as temp_file:
                    json.dump(credentials_info, temp_file)
                    temp_credentials_path = temp_file.name
                
                os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = temp_credentials_path
                client = texttospeech.TextToSpeechClient()
                os.unlink(temp_credentials_path)
                
            except json.JSONDecodeError:
                raise Exception("無效的JSON格式服務帳戶密鑰")
        else:
            url = f"https://texttospeech.googleapis.com/v1/text:synthesize?key={api_key}"
            
            voice_name = service_config['voices'].get(lang, service_config['voices']['zh'])
            language_code = 'en-US' if lang == 'en' else 'cmn-TW'
            
            payload = {
                "input": {"text": text},
                "voice": {
                    "languageCode": language_code,
                    "name": voice_name
                },
                "audioConfig": {
                    "audioEncoding": "MP3"
                }
            }
            
            headers = {
                "Content-Type": "application/json"
            }
            
            response = requests.post(url, json=payload, headers=headers, timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                if 'audioContent' in result:
                    audio_data = base64.b64decode(result['audioContent'])
                    print(f"[INFO] Google TTS合成成功，音頻大小: {len(audio_data)} bytes")
                    return audio_data
                else:
                    raise Exception("API回應中沒有音頻內容")
            else:
                error_msg = f"HTTP {response.status_code}"
                try:
                    error_detail = response.json()
                    error_msg += f": {error_detail.get('error', {}).get('message', 'Unknown error')}"
                except:
                    error_msg += f": {response.text[:200]}"
                raise Exception(error_msg)
        
        if 'client' in locals():
            synthesis_input = texttospeech.SynthesisInput(text=text)
            voice = texttospeech.VoiceSelectionParams(
                language_code='en-US' if lang == 'en' else 'cmn-TW',
                name=service_config['voices'].get(lang, service_config['voices']['zh'])
            )
            audio_config = texttospeech.AudioConfig(
                audio_encoding=texttospeech.AudioEncoding.MP3
            )
            
            response = client.synthesize_speech(
                input=synthesis_input, voice=voice, audio_config=audio_config
            )
            
            print(f"[INFO] Google TTS合成成功，音頻大小: {len(response.audio_content)} bytes")
            return response.audio_content
        
    except ImportError:
        print("[ERROR] google-cloud-texttospeech 或 requests 模組未安裝")
        return None
    except Exception as e:
        print(f"[ERROR] Google TTS錯誤: {e}")
        return None

def synthesize_azure_tts(text, lang, service_config):
    """Azure Cognitive Services TTS合成"""
    try:
        import azure.cognitiveservices.speech as speechsdk
        
        api_key = service_config.get('api_key')
        region = service_config.get('region', 'eastus')
        
        if not api_key:
            raise Exception("Azure TTS API密鑰未設置")
        
        speech_config = speechsdk.SpeechConfig(subscription=api_key, region=region)
        speech_config.speech_synthesis_voice_name = service_config['voices'].get(lang, service_config['voices']['zh'])
        speech_config.set_speech_synthesis_output_format(speechsdk.SpeechSynthesisOutputFormat.Audio16Khz32KBitRateMonoMp3)
        
        synthesizer = speechsdk.SpeechSynthesizer(speech_config=speech_config, audio_config=None)
        result = synthesizer.speak_text_async(text).get()
        
        if result.reason == speechsdk.ResultReason.SynthesizingAudioCompleted:
            return result.audio_data
        else:
            raise Exception(f"Azure TTS合成失敗: {result.reason}")
            
    except ImportError:
        print("[ERROR] azure-cognitiveservices-speech 模組未安裝")
        return None
    except Exception as e:
        print(f"[ERROR] Azure TTS錯誤: {e}")
        return None

def synthesize_elevenlabs_tts(text, lang, service_config):
    """ElevenLabs TTS合成"""
    try:
        api_key = service_config.get('api_key')
        if not api_key:
            raise Exception("ElevenLabs API密鑰未設置")
        
        text = text.strip()
        if not text:
            print("[ERROR] ElevenLabs TTS: 文本為空")
            return None
        
        if len(text) > 2500:
            text = text[:2500] + "..."
        
        voice_id = service_config['voices'].get(lang, service_config['voices']['en'])
        
        print(f"[INFO] ElevenLabs TTS使用語音ID: {voice_id}, 文本長度: {len(text)}")
        
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
        
        headers = {
            "Accept": "audio/mpeg",
            "Content-Type": "application/json",
            "xi-api-key": api_key
        }
        
        data = {
            "text": text,
            "model_id": "eleven_multilingual_v2",
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.5,
                "style": 0.0,
                "use_speaker_boost": True
            }
        }
        
        response = requests.post(url, json=data, headers=headers, timeout=30)
        
        if response.status_code == 200:
            audio_data = response.content
            print(f"[INFO] ElevenLabs TTS合成成功，音頻大小: {len(audio_data)} bytes")
            return audio_data
        else:
            error_msg = f"HTTP {response.status_code}"
            try:
                error_detail = response.json()
                error_msg += f": {error_detail.get('detail', {}).get('message', 'Unknown error')}"
            except:
                error_msg += f": {response.text[:200]}"
            raise Exception(error_msg)
            
    except ImportError:
        print("[ERROR] requests 模組未安裝")
        return None
    except Exception as e:
        print(f"[ERROR] ElevenLabs TTS錯誤: {e}")
        return None
