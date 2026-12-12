import sounddevice as sd
import speech_recognition as sr

taxa = 48000
duracao = 5

reconhecedor = sr.Recognizer()

print("Escutando...")

audio = sd.rec(
    taxa * duracao,
    samplerate=taxa,
    channels=1,
    dtype="int16"
)

sd.wait()

dados = sr.AudioData(audio.tobytes(), taxa, 2)

print("Processando...")

try:
    texto = reconhecedor.recognize_google(
        dados,
        language="pt-BR"
    )

    print("Você disse:", texto)

except sr.UnknownValueError:
    print("Não foi possível entender a fala.")

except sr.RequestError as erro:
    print("Erro de conexão:", erro)