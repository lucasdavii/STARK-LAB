// STARK LAB - firmware de testes de bancada
// Separado do firmware definitivo em firmware/stark_lab/.
// Monitor Serial: 115200 baud, fim de linha LF ou CRLF.

#include <Arduino.h>
#include <esp_arduino_version.h>
#include <DHT.h>
#include <LiquidCrystal.h>
#include <cJSON.h>

namespace Pino {
constexpr uint8_t OLHOS = 2;
constexpr uint8_t REATOR = 23;
constexpr uint8_t LUZES = 13;
constexpr uint8_t TRIG = 18;
constexpr uint8_t ECHO = 19;
constexpr uint8_t DHT = 15;
constexpr uint8_t LDR = 34;
constexpr uint8_t KY = 35;
constexpr uint8_t BUZZER = 33;
constexpr uint8_t LCD_RS = 21;
constexpr uint8_t LCD_E = 22;
constexpr uint8_t LCD_D4 = 25;
constexpr uint8_t LCD_D5 = 26;
constexpr uint8_t LCD_D6 = 27;
constexpr uint8_t LCD_D7 = 32;
}

constexpr uint32_t SERIAL_BAUD = 115200;
constexpr uint32_t PWM_HZ = 5000;
constexpr uint8_t PWM_BITS = 8;
constexpr uint16_t MAX_LINHA = 2048;
constexpr uint16_t MAX_TEXTO = 33;

// Reative apenas após reinstalar os componentes e conferir as ligações.
constexpr bool DHT_INSTALADO = false;
constexpr bool LCD_INSTALADO = false;
constexpr bool BUZZER_INSTALADO = false;
constexpr bool KY_INSTALADO = false;

// Sensores começam desativados: instale e confira cada ligação antes de habilitar.
bool sensorDhtAtivo = false;
bool sensorDistanciaAtivo = false;
bool sensorLdrAtivo = true;
bool sensorKyAtivo = false;
bool kyAnalogico = true;
bool kyAtivoBaixo = true;
bool lcdAtivo = LCD_INSTALADO;
bool pwmOlhosDisponivel = false;
bool pwmReatorDisponivel = false;
bool pwmLuzesDisponivel = false;
bool sessaoSerialNegociada = false;
uint8_t brilhoOlhos = 0;
uint8_t brilhoReator = 0;
uint8_t brilhoLuzes = 0;
uint8_t limiteEscuroPct = 60;
uint32_t buzzerAte = 0;
uint16_t buzzerHz = 1500;
uint32_t ultimoPacoteSerialMs = 0;
char textoLCDAtual[MAX_TEXTO + 1] = "";
uint32_t ultimaLeituraDhtMs = 0;
float temperaturaDht = NAN;
float umidadeDht = NAN;

DHT dht(Pino::DHT, DHT22);
LiquidCrystal lcd(Pino::LCD_RS, Pino::LCD_E, Pino::LCD_D4, Pino::LCD_D5,
                  Pino::LCD_D6, Pino::LCD_D7);

char linhaSerial[MAX_LINHA + 1];
uint16_t tamanhoLinha = 0;
bool descartarLinha = false;

struct RespostaEmCache {
  char id[65];
  char json[512];
};
RespostaEmCache cacheRespostas[8]{};
uint8_t proximaRespostaCache = 0;

struct LeituraSensor {
  bool valida;
  float temperatura;
  float umidade;
  float distancia;
  uint16_t ldrRaw;
  uint8_t ldrPct;
  uint16_t kyRaw;
  uint8_t kyPct;
  bool kyAtivo;
};

void escreverPwm(uint8_t pino, uint8_t canal, uint8_t valor) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  (void)canal;
  ledcWrite(pino, valor);
#else
  ledcWrite(canal, valor);
#endif
}

bool iniciarPwm(uint8_t pino, uint8_t canal) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  (void)canal;
  return ledcAttach(pino, PWM_HZ, PWM_BITS);
#else
  if (ledcSetup(canal, PWM_HZ, PWM_BITS) <= 0) return false;
  ledcAttachPin(pino, canal);
  return true;
#endif
}

bool lerDhtComIntervalo() {
  const uint32_t agora = millis();
  if (!ultimaLeituraDhtMs || agora - ultimaLeituraDhtMs >= 2200) {
    umidadeDht = dht.readHumidity();
    temperaturaDht = dht.readTemperature();
    ultimaLeituraDhtMs = agora;
  }
  return isfinite(temperaturaDht) && isfinite(umidadeDht);
}

bool definirBrilho(const char* dispositivo, uint8_t valor) {
  if (!strcmp(dispositivo, "helmet_eyes") || !strcmp(dispositivo, "olhos")) {
    if (!pwmOlhosDisponivel) return false;
    escreverPwm(Pino::OLHOS, 0, valor);
    brilhoOlhos = valor;
    return true;
  }
  if (!strcmp(dispositivo, "arc") || !strcmp(dispositivo, "reator")) {
    if (!pwmReatorDisponivel) return false;
    escreverPwm(Pino::REATOR, 1, valor);
    brilhoReator = valor;
    return true;
  }
  if (!strcmp(dispositivo, "lab_lights") || !strcmp(dispositivo, "luzes")) {
    if (!pwmLuzesDisponivel) return false;
    escreverPwm(Pino::LUZES, 2, valor);
    brilhoLuzes = valor;
    return true;
  }
  return false;
}

uint8_t obterBrilho(const char* dispositivo) {
  if (!strcmp(dispositivo, "helmet_eyes")) return brilhoOlhos;
  if (!strcmp(dispositivo, "arc")) return brilhoReator;
  if (!strcmp(dispositivo, "lab_lights")) return brilhoLuzes;
  return 0;
}

bool textoLCDValido(const char* texto) {
  if (!texto) return false;
  uint8_t linha = 0;
  uint8_t colunas = 0;
  for (const char* p = texto; *p; ++p) {
    if (*p == '\n') {
      if (linha != 0 || colunas > 16) return false;
      ++linha;
      colunas = 0;
    } else {
      if ((uint8_t)*p < 32 || colunas >= 16) return false;
      ++colunas;
    }
  }
  return linha <= 1 && colunas <= 16;
}

void escreverLCD(const char* texto) {
  if (!lcdAtivo || !textoLCDValido(texto)) return;
  strncpy(textoLCDAtual, texto, MAX_TEXTO);
  textoLCDAtual[MAX_TEXTO] = '\0';
  lcd.clear();
  char copia[MAX_TEXTO + 1];
  strncpy(copia, texto, MAX_TEXTO);
  copia[MAX_TEXTO] = '\0';
  char* segunda = strchr(copia, '\n');
  if (!segunda) segunda = strchr(copia, '|');
  if (segunda) {
    *segunda++ = '\0';
    lcd.setCursor(0, 0);
    for (uint8_t i = 0; i < 16 && copia[i]; ++i) lcd.print(copia[i]);
    lcd.setCursor(0, 1);
    for (uint8_t i = 0; i < 16 && segunda[i]; ++i) lcd.print(segunda[i]);
  } else {
    lcd.setCursor(0, 0);
    for (uint8_t i = 0; i < 16 && copia[i]; ++i) lcd.print(copia[i]);
  }
}

void tocarBuzzer(uint16_t frequencia, uint16_t duracaoMs) {
  if (!BUZZER_INSTALADO) return;
  if (frequencia < 80 || frequencia > 5000 || duracaoMs < 1 || duracaoMs > 1000) {
    Serial.println(F("ERRO: frequência 80..5000 Hz e duração 1..1000 ms."));
    return;
  }
  buzzerHz = frequencia;
  buzzerAte = millis() + duracaoMs;
  tone(Pino::BUZZER, frequencia, duracaoMs);
}

LeituraSensor lerSensores(bool medirDistancia) {
  LeituraSensor r{};
  r.valida = true;

  if (sensorDhtAtivo) {
    lerDhtComIntervalo();
    r.umidade = umidadeDht;
    r.temperatura = temperaturaDht;
    if (!isfinite(r.umidade) || !isfinite(r.temperatura)) r.valida = false;
  }

  if (sensorDistanciaAtivo && medirDistancia) {
    digitalWrite(Pino::TRIG, LOW);
    delayMicroseconds(3);
    digitalWrite(Pino::TRIG, HIGH);
    delayMicroseconds(10);
    digitalWrite(Pino::TRIG, LOW);
    const unsigned long duracao = pulseIn(Pino::ECHO, HIGH, 23200UL);
    r.distancia = duracao >= 116 && duracao <= 23200 ? duracao * 0.01715f : NAN;
    if (!isfinite(r.distancia)) r.valida = false;
  }

  if (sensorLdrAtivo) {
    r.ldrRaw = analogRead(Pino::LDR);
    r.ldrPct = (uint8_t)constrain(map(r.ldrRaw, 0, 4095, 0, 100), 0, 100);
  }

  if (sensorKyAtivo) {
    if (kyAnalogico) {
      r.kyRaw = analogRead(Pino::KY);
      r.kyPct = (uint8_t)constrain(map(r.kyRaw, 0, 4095, 0, 100), 0, 100);
      r.kyAtivo = r.kyPct >= 50;
    } else {
      const bool nivelAlto = digitalRead(Pino::KY) == HIGH;
      r.kyRaw = nivelAlto ? 4095 : 0;
      r.kyAtivo = kyAtivoBaixo ? !nivelAlto : nivelAlto;
      r.kyPct = r.kyAtivo ? 100 : 0;
    }
  }
  return r;
}

void imprimirStatusSensor(const char* nome, bool ativo) {
  Serial.printf("  %-10s %s\n", nome, ativo ? "ATIVO" : "desativado");
}

void imprimirDiagnostico(bool lerAgora) {
  Serial.println(F("=== DIAGNOSTICO DE BANCADA ==="));
  Serial.println(F("Os estados abaixo confirmam apenas o firmware, nao a montagem."));
  Serial.printf("PWM iluminacao vermelha D2: %u/255 (%s)\n", brilhoOlhos,
                pwmOlhosDisponivel ? "canal pronto" : "falha ao iniciar");
  Serial.printf("PWM reator D23: %u/255 (%s)\n", brilhoReator,
                pwmReatorDisponivel ? "canal pronto" : "falha ao iniciar");
  Serial.printf("PWM indicadores brancos D13: %u/255 (%s)\n", brilhoLuzes,
                pwmLuzesDisponivel ? "canal pronto" : "falha ao iniciar");
  if (LCD_INSTALADO) Serial.printf("LCD: %s\n", lcdAtivo ? "habilitado no firmware" : "desativado");
  if (DHT_INSTALADO) imprimirStatusSensor("DHT22 D15", sensorDhtAtivo);
  imprimirStatusSensor("HC-SR04", sensorDistanciaAtivo);
  imprimirStatusSensor("LDR D34", sensorLdrAtivo);
  imprimirStatusSensor("KY D35", sensorKyAtivo);
  if (sensorKyAtivo) Serial.printf("  KY modo: %s; polaridade ativa: %s\n",
      kyAnalogico ? "analogico" : "digital", kyAtivoBaixo ? "baixa" : "alta");
  if (sensorLdrAtivo || sensorKyAtivo || sensorDhtAtivo || sensorDistanciaAtivo) {
    LeituraSensor r = lerSensores(true);
    if (sensorDhtAtivo) {
      if (isfinite(r.temperatura) && isfinite(r.umidade))
        Serial.printf("DHT22: %.1f C, %.1f %%\n", r.temperatura, r.umidade);
      else Serial.println(F("DHT22: sem leitura valida; confira alimentacao, DATA e pull-up."));
    }
    if (sensorDistanciaAtivo) {
      if (isfinite(r.distancia))
        Serial.printf("HC-SR04: %.1f cm; presenca=%s\n", r.distancia,
                      r.distancia <= 75.0f ? "sim" : "nao");
      else Serial.println(F("HC-SR04: sem eco; confira TRIG/ECHO e divisor de tensao."));
    }
    if (sensorLdrAtivo)
      Serial.printf("LDR D34: ADC %u/4095, escuridao %u%%, escuro=%s\n",
                    r.ldrRaw, r.ldrPct, r.ldrPct >= limiteEscuroPct ? "sim" : "nao");
    if (sensorKyAtivo)
      Serial.printf("KY D35: ADC %u/4095, nivel %u%%, ativo=%s\n",
                    r.kyRaw, r.kyPct, r.kyAtivo ? "sim" : "nao");
  } else if (lerAgora) {
    Serial.println(F("Sensores desativados; nenhum sensor foi lido."));
  }
  Serial.println(F("=== FIM DO DIAGNOSTICO ==="));
}

void piscarSaida(const char* nome) {
  const uint8_t valores[] = {32, 96, 180, 255, 0};
  for (uint8_t valor : valores) {
    definirBrilho(nome, valor);
    delay(220);
  }
}

void testarSaidas() {
  Serial.println(F("Teste sequencial de saidas. Nenhum valor significa validacao fisica."));
  Serial.println(F("Iluminacao geral vermelha D2"));
  piscarSaida("olhos");
  Serial.println(F("Reator ARC D23"));
  piscarSaida("reator");
  Serial.println(F("Indicadores brancos D13"));
  piscarSaida("luzes");
}

void testarLCD() {
  if (!lcdAtivo) {
    Serial.println(F("LCD desativado na configuracao do firmware."));
    return;
  }
  escreverLCD("STARK LAB|LCD 16x2 OK");
  Serial.println(F("Padrao de teste enviado ao LCD (confira visualmente o display)."));
}

void testarTudo() {
  testarSaidas();
  if (lcdAtivo) testarLCD();
  if (BUZZER_INSTALADO) tocarBuzzer(1500, 250);
  imprimirDiagnostico(true);
  Serial.println(F("Teste coletivo concluido; confirme cada resultado fisicamente."));
}

void imprimirAjuda() {
  Serial.println(F("\n=== JARVIS / STARK LAB - BANCADA ==="));
  Serial.println(F("luzes on|off|pwm N (D2) | reator on|off|pwm N (D23)"));
  Serial.println(F("indicadores on|off|pwm N (D13)"));
  Serial.println(F("todos on | todos off | testar olhos|reator|luzes|saidas|tudo"));
  Serial.println(F("sensor hc|ldr on|off | sensor todos on|off"));
  Serial.println(F("ler hc|ldr | diagnostico"));
  if (DHT_INSTALADO) Serial.println(F("sensor dht on|off | ler dht"));
  if (KY_INSTALADO) Serial.println(F("ky modo analogico|digital | ky ativo baixo|alto"));
  Serial.println(F("ldr limite 0..100"));
  if (LCD_INSTALADO) Serial.println(F("lcd texto LINHA1|LINHA2 | lcd limpar | lcd teste | lcd on|off"));
  Serial.println(F("status | ajuda"));
  Serial.println(F("Sensores iniciam desativados. JSON Lines v1 tambem aceito a 115200 baud.\n"));
}

void imprimirStatus() {
  Serial.println(F("Estado do firmware de bancada:"));
  Serial.printf("  luzes_vermelhas=%u reator=%u indicadores_brancos=%u (PWM 0..255)\n",
                brilhoOlhos, brilhoReator, brilhoLuzes);
  if (LCD_INSTALADO) Serial.printf("  lcd=%s\n", lcdAtivo ? "ligado" : "desligado");
  Serial.printf("  buzzer=%s\n", buzzerAte > millis() ? "tocando" : "silencioso");
  if (DHT_INSTALADO) imprimirStatusSensor("DHT22", sensorDhtAtivo);
  imprimirStatusSensor("HC-SR04", sensorDistanciaAtivo);
  imprimirStatusSensor("LDR", sensorLdrAtivo);
  imprimirStatusSensor("KY", sensorKyAtivo);
}

bool definirSensor(const String& nome, bool ativo) {
  if (nome == "dht" || nome == "dht22") {
    if (ativo && !DHT_INSTALADO) { Serial.println(F("DHT desativado na configuracao.")); return true; }
    sensorDhtAtivo = ativo;
  }
  else if (nome == "hc" || nome == "hc-sr04" || nome == "distancia") sensorDistanciaAtivo = ativo;
  else if (nome == "ldr") sensorLdrAtivo = ativo;
  else if (nome == "ky") { if (ativo && !KY_INSTALADO) return false; sensorKyAtivo = ativo; }
  else if (nome == "todos" || nome == "all") {
    sensorDhtAtivo = DHT_INSTALADO && ativo;
    sensorDistanciaAtivo = sensorLdrAtivo = ativo;
    sensorKyAtivo = KY_INSTALADO && ativo;
  } else return false;
  Serial.printf("Sensor %s: %s. Isso altera somente a leitura/advertencia do firmware.\n",
                nome.c_str(), ativo ? "ativado" : "desativado");
  return true;
}

void comandoTexto(char* texto) {
  String cmd(texto);
  cmd.trim();
  if (!cmd.length()) return;
  String baixo = cmd;
  baixo.toLowerCase();

  if (baixo == "ajuda" || baixo == "help" || baixo == "?") {
    imprimirAjuda();
    return;
  }
  if (baixo == "status") {
    imprimirStatus();
    return;
  }
  if (baixo == "diagnostico" || baixo == "diagnóstico" || baixo == "diag") {
    imprimirDiagnostico(true);
    return;
  }
  if (baixo.startsWith("sensor ")) {
    int separador = baixo.indexOf(' ', 7);
    if (separador < 0) {
      Serial.println(F("Uso: sensor dht|hc|ldr|ky|todos on|off"));
      return;
    }
    String nome = baixo.substring(7, separador);
    String estado = baixo.substring(separador + 1);
    estado.trim();
    if (estado != "on" && estado != "off") {
      Serial.println(F("Use on ou off."));
      return;
    }
    if (!definirSensor(nome, estado == "on"))
      Serial.println(F("Sensor desconhecido. Use dht, hc, ldr, ky ou todos."));
    return;
  }
  if (baixo == "todos on" || baixo == "all on") {
    definirBrilho("olhos", 255); definirBrilho("reator", 255); definirBrilho("luzes", 255);
    Serial.println(F("Tres saidas em PWM 255."));
    return;
  }
  if (baixo == "todos off" || baixo == "all off") {
    definirBrilho("olhos", 0); definirBrilho("reator", 0); definirBrilho("luzes", 0);
    if (BUZZER_INSTALADO) { noTone(Pino::BUZZER); digitalWrite(Pino::BUZZER, LOW); } buzzerAte = 0;
    Serial.println(F("Saidas desligadas."));
    return;
  }
  if (baixo == "testar saidas" || baixo == "test outputs") { testarSaidas(); return; }
  if (baixo == "testar tudo" || baixo == "test all") { testarTudo(); return; }
  if (baixo == "testar lcd" || baixo == "lcd teste" || baixo == "lcd test") { testarLCD(); return; }
  if (baixo == "lcd limpar" || baixo == "lcd clear") {
    if (!lcdAtivo) { Serial.println(F("LCD desativado na configuracao.")); return; }
    lcd.clear();
    Serial.println(F("LCD limpo."));
    return;
  }
  if (baixo == "lcd on") { if (!LCD_INSTALADO) { Serial.println(F("LCD desativado na configuracao.")); return; } lcdAtivo = true; lcd.begin(16, 2); Serial.println(F("LCD habilitado.")); return; }
  if (baixo == "lcd off") { lcdAtivo = false; Serial.println(F("LCD desabilitado.")); return; }
  if (baixo.startsWith("lcd texto ") || baixo.startsWith("lcd text ")) {
    const uint8_t p = baixo.startsWith("lcd texto ") ? 10 : 9;
    String conteudo = cmd.substring(p);
    conteudo.replace("|", "\n");
    if (!textoLCDValido(conteudo.c_str())) {
      Serial.println(F("LCD aceita ate 16 caracteres em cada uma de duas linhas."));
      return;
    }
    escreverLCD(conteudo.c_str());
    Serial.println(F("Texto enviado ao LCD."));
    return;
  }
  if (baixo.startsWith("ky modo ") || baixo.startsWith("ky mode ")) {
    if (baixo.endsWith("analogico") || baixo.endsWith("analog")) {
      kyAnalogico = true; Serial.println(F("KY configurado para leitura analogica."));
    } else if (baixo.endsWith("digital")) {
      kyAnalogico = false; Serial.println(F("KY configurado para leitura digital."));
    } else Serial.println(F("Use: ky modo analogico|digital"));
    return;
  }
  if (baixo == "ky ativo baixo" || baixo == "ky active low") {
    kyAtivoBaixo = true; Serial.println(F("Nivel baixo indica deteccao digital KY."));
    return;
  }
  if (baixo == "ky ativo alto" || baixo == "ky active high") {
    kyAtivoBaixo = false; Serial.println(F("Nivel alto indica deteccao digital KY."));
    return;
  }
  if (baixo.startsWith("ldr limite ")) {
    int valor = baixo.substring(11).toInt();
    if (valor < 0 || valor > 100) Serial.println(F("Limite deve ficar entre 0 e 100."));
    else { limiteEscuroPct = (uint8_t)valor; Serial.printf("Limiar escuro=%u%%.\n", limiteEscuroPct); }
    return;
  }
  if (baixo == "buzzer on" && BUZZER_INSTALADO) {
    noTone(Pino::BUZZER); buzzerAte = 0; digitalWrite(Pino::BUZZER, HIGH);
    Serial.println(F("Buzzer em nivel alto. Use beep para buzzer passivo."));
    return;
  }
  if (baixo == "buzzer off" && BUZZER_INSTALADO) {
    noTone(Pino::BUZZER); buzzerAte = 0; digitalWrite(Pino::BUZZER, LOW);
    Serial.println(F("Buzzer desligado."));
    return;
  }
  if (baixo.startsWith("beep") || baixo.startsWith("bip")) {
    int hz = 1500, ms = 200;
    sscanf(baixo.c_str(), "%*s %d %d", &hz, &ms);
    tocarBuzzer((uint16_t)hz, (uint16_t)ms);
    return;
  }
  if (baixo.startsWith("ler ") || baixo.startsWith("read ")) {
    String nome = baixo.substring(baixo.indexOf(' ') + 1);
    if (nome == "dht" || nome == "dht22") {
      if (!sensorDhtAtivo) Serial.println(F("DHT22 desativado. Use: sensor dht on"));
      else {
        LeituraSensor r = lerSensores(false);
        if (isfinite(r.temperatura) && isfinite(r.umidade))
          Serial.printf("DHT22: %.1f C, %.1f %%\n", r.temperatura, r.umidade);
        else Serial.println(F("Sem leitura DHT valida."));
      }
    } else if (nome == "hc" || nome == "hc-sr04" || nome == "distancia") {
      if (!sensorDistanciaAtivo) Serial.println(F("HC-SR04 desativado. Use: sensor hc on"));
      else {
        LeituraSensor r = lerSensores(true);
        if (isfinite(r.distancia))
          Serial.printf("HC-SR04: %.1f cm; presenca=%s\n", r.distancia,
                        r.distancia <= 75 ? "sim" : "nao");
        else Serial.println(F("Sem eco HC-SR04."));
      }
    } else if (nome == "ldr") {
      if (!sensorLdrAtivo) Serial.println(F("LDR desativado. Use: sensor ldr on"));
      else {
        LeituraSensor r = lerSensores(false);
        Serial.printf("LDR: ADC %u/4095, escuro %u%%, escuro=%s\n", r.ldrRaw, r.ldrPct,
                      r.ldrPct >= limiteEscuroPct ? "sim" : "nao");
      }
    } else if (nome == "ky") {
      if (!sensorKyAtivo) Serial.println(F("KY desativado. Use: sensor ky on"));
      else {
        LeituraSensor r = lerSensores(false);
        Serial.printf("KY: ADC %u/4095, nivel %u%%, deteccao=%s\n", r.kyRaw, r.kyPct,
                      r.kyAtivo ? "sim" : "nao");
      }
    } else Serial.println(F("Sensor desconhecido."));
    return;
  }

  char nomeSaida[24] = {};
  char acao[24] = {};
  int valor = -1;
  if (sscanf(baixo.c_str(), "%23s %23s %d", nomeSaida, acao, &valor) >= 2) {
    const char* id = nullptr;
    if (!strcmp(nomeSaida, "luzes") || !strcmp(nomeSaida, "geral") || !strcmp(nomeSaida, "olhos")) id = "olhos";
    else if (!strcmp(nomeSaida, "reator") || !strcmp(nomeSaida, "arc")) id = "reator";
    else if (!strcmp(nomeSaida, "indicadores") || !strcmp(nomeSaida, "branco")) id = "luzes";
    if (id) {
      if (!strcmp(acao, "on") || !strcmp(acao, "ligar")) {
        definirBrilho(id, 255); Serial.printf("%s: PWM 255.\n", nomeSaida); return;
      }
      if (!strcmp(acao, "off") || !strcmp(acao, "desligar")) {
        definirBrilho(id, 0); Serial.printf("%s: PWM 0.\n", nomeSaida); return;
      }
      if (!strcmp(acao, "pwm") && valor >= 0 && valor <= 255) {
        definirBrilho(id, (uint8_t)valor);
        Serial.printf("%s: PWM %d.\n", nomeSaida, valor); return;
      }
      Serial.println(F("Use on, off ou pwm 0..255."));
      return;
    }
  }

  Serial.println(F("Comando nao reconhecido. Digite ajuda."));
}

void adicionarCapacidade(cJSON* dispositivos, const char* nome, bool leitura,
                         const char* escrita = nullptr) {
  cJSON* capacidades = cJSON_AddArrayToObject(dispositivos, nome);
  if (leitura) cJSON_AddItemToArray(capacidades, cJSON_CreateString("read"));
  if (escrita) cJSON_AddItemToArray(capacidades, cJSON_CreateString(escrita));
}

bool payloadVazio(cJSON* payload) {
  return !payload || (cJSON_IsObject(payload) && payload->child == nullptr);
}

void adicionarLeitura(cJSON* resposta, const char* dispositivo) {
  cJSON* dados = cJSON_AddObjectToObject(resposta, "payload");
  bool sucesso = false;
  if (!strcmp(dispositivo, "esp32")) {
    cJSON_AddBoolToObject(dados, "conectado", true);
    sucesso = true;
  } else if (!strcmp(dispositivo, "helmet_eyes")) {
    cJSON_AddNumberToObject(dados, "brightness", brilhoOlhos);
    sucesso = true;
  } else if (!strcmp(dispositivo, "arc")) {
    cJSON_AddNumberToObject(dados, "brightness", brilhoReator);
    sucesso = true;
  } else if (!strcmp(dispositivo, "lab_lights")) {
    cJSON_AddNumberToObject(dados, "brightness", brilhoLuzes);
    sucesso = true;
  } else if (!strcmp(dispositivo, "lcd")) {
    cJSON_AddStringToObject(dados, "texto", textoLCDAtual);
    sucesso = lcdAtivo;
  } else if (BUZZER_INSTALADO && !strcmp(dispositivo, "buzzer")) {
    cJSON_AddNumberToObject(dados, "alerta_ms", buzzerAte > millis() ? 1 : 0);
    sucesso = true;
  } else if (!strcmp(dispositivo, "dht22") && sensorDhtAtivo) {
    LeituraSensor r = lerSensores(false);
    if (isfinite(r.temperatura) && isfinite(r.umidade)) {
      cJSON_AddNumberToObject(dados, "temperatura", r.temperatura);
      cJSON_AddNumberToObject(dados, "umidade", r.umidade);
      sucesso = true;
    }
  } else if (!strcmp(dispositivo, "hc_sr04") && sensorDistanciaAtivo) {
    LeituraSensor r = lerSensores(true);
    if (isfinite(r.distancia)) {
      cJSON_AddNumberToObject(dados, "distancia", r.distancia);
      cJSON_AddBoolToObject(dados, "presenca", r.distancia <= 75.0f);
      sucesso = true;
    }
  } else if (!strcmp(dispositivo, "ldr") && sensorLdrAtivo) {
    LeituraSensor r = lerSensores(false);
    // A leitura física crua cresce no escuro; a API Python espera luz crescente.
    cJSON_AddNumberToObject(dados, "luminosidade", 100 - r.ldrPct);
    sucesso = true;
  } else if (!strcmp(dispositivo, "ky") && sensorKyAtivo) {
    LeituraSensor r = lerSensores(false);
    cJSON_AddNumberToObject(dados, "som", r.kyPct);
    sucesso = true;
  }
  cJSON_AddBoolToObject(resposta, "success", sucesso);
  if (!sucesso) cJSON_AddStringToObject(resposta, "code", "disabled_or_unavailable");
}

void enviarJson(cJSON* resposta, const char* id, bool armazenar) {
  char* serializado = cJSON_PrintUnformatted(resposta);
  if (!serializado) return;
  Serial.println(serializado);
  if (armazenar && strlen(serializado) < sizeof(cacheRespostas[0].json)) {
    RespostaEmCache& entrada = cacheRespostas[proximaRespostaCache++ % 8];
    strncpy(entrada.id, id, sizeof(entrada.id) - 1);
    entrada.id[sizeof(entrada.id) - 1] = '\0';
    strncpy(entrada.json, serializado, sizeof(entrada.json) - 1);
    entrada.json[sizeof(entrada.json) - 1] = '\0';
  }
  cJSON_free(serializado);
}

bool responderCache(const char* id) {
  for (const RespostaEmCache& entrada : cacheRespostas) {
    if (entrada.id[0] && !strcmp(entrada.id, id)) {
      Serial.println(entrada.json);
      return true;
    }
  }
  return false;
}

void processarJson(char* texto) {
  cJSON* pedido = cJSON_ParseWithOpts(texto, nullptr, 1);
  if (!cJSON_IsObject(pedido)) {
    cJSON_Delete(pedido);
    Serial.println(F("{\"type\":\"error\",\"code\":\"invalid_json\"}"));
    return;
  }
  cJSON* idItem = cJSON_GetObjectItemCaseSensitive(pedido, "id");
  cJSON* tipoItem = cJSON_GetObjectItemCaseSensitive(pedido, "type");
  cJSON* versao = cJSON_GetObjectItemCaseSensitive(pedido, "version");
  const char* id = cJSON_GetStringValue(idItem);
  const char* tipo = cJSON_GetStringValue(tipoItem);
  if (!id || !tipo || !*id || strlen(id) > 64) {
    cJSON_Delete(pedido);
    Serial.println(F("{\"type\":\"error\",\"code\":\"invalid_header\"}"));
    return;
  }

  cJSON* resposta = cJSON_CreateObject();
  cJSON_AddNumberToObject(resposta, "version", 1);
  cJSON_AddStringToObject(resposta, "id", id);

  if (!cJSON_IsNumber(versao) || versao->valuedouble != 1) {
    cJSON_AddStringToObject(resposta, "type", "error");
    cJSON_AddStringToObject(resposta, "code", "unsupported_version");
    enviarJson(resposta, id, false);
  } else if (!strcmp(tipo, "handshake")) {
    cJSON* payload = cJSON_GetObjectItemCaseSensitive(pedido, "payload");
    cJSON* versoes = cJSON_GetObjectItemCaseSensitive(payload, "versions");
    cJSON* item = nullptr;
    bool suportada = false;
    cJSON_ArrayForEach(item, versoes) {
      if (cJSON_IsNumber(item) && item->valuedouble == 1) suportada = true;
    }
    cJSON_AddStringToObject(resposta, "type", "handshake");
    cJSON* dados = cJSON_AddObjectToObject(resposta, "payload");
    cJSON_AddNumberToObject(dados, "selected", suportada ? 1 : 0);
    cJSON* dispositivos = cJSON_AddObjectToObject(dados, "devices");
    adicionarCapacidade(dispositivos, "esp32", true);
    adicionarCapacidade(dispositivos, "helmet_eyes", true, "set_brightness");
    adicionarCapacidade(dispositivos, "arc", true, "set_brightness");
    adicionarCapacidade(dispositivos, "lab_lights", true, "set_brightness");
    if (lcdAtivo) adicionarCapacidade(dispositivos, "lcd", true, "set_text");
    if (BUZZER_INSTALADO) adicionarCapacidade(dispositivos, "buzzer", true, "beep");
    if (sensorDhtAtivo) adicionarCapacidade(dispositivos, "dht22", true);
    if (sensorDistanciaAtivo) adicionarCapacidade(dispositivos, "hc_sr04", true);
    if (sensorLdrAtivo) adicionarCapacidade(dispositivos, "ldr", true);
    if (sensorKyAtivo) adicionarCapacidade(dispositivos, "ky", true);
    cJSON_AddBoolToObject(dados, "emulated", false);
    sessaoSerialNegociada = suportada;
    ultimoPacoteSerialMs = millis();
    if (!suportada) {
      definirBrilho("olhos", 0);
      definirBrilho("reator", 0);
      definirBrilho("luzes", 0);
      if (BUZZER_INSTALADO) { noTone(Pino::BUZZER); digitalWrite(Pino::BUZZER, LOW); }
      buzzerAte = 0;
    }
    enviarJson(resposta, id, false);
  } else if (!strcmp(tipo, "heartbeat") && sessaoSerialNegociada) {
    ultimoPacoteSerialMs = millis();
    cJSON_AddStringToObject(resposta, "type", "heartbeat");
    enviarJson(resposta, id, false);
  } else if (!strcmp(tipo, "request") && sessaoSerialNegociada) {
    ultimoPacoteSerialMs = millis();
    if (responderCache(id)) {
      cJSON_Delete(resposta);
      cJSON_Delete(pedido);
      return;
    }
    const char* dispositivo = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(pedido, "device"));
    const char* acao = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(pedido, "action"));
    cJSON* payload = cJSON_GetObjectItemCaseSensitive(pedido, "payload");
    cJSON_AddStringToObject(resposta, "type", "response");
    if (!dispositivo || !acao) {
      cJSON_AddObjectToObject(resposta, "payload");
      cJSON_AddBoolToObject(resposta, "success", false);
      cJSON_AddStringToObject(resposta, "code", "invalid_request");
    } else if (!strcmp(acao, "read") && payloadVazio(payload)) {
      adicionarLeitura(resposta, dispositivo);
    } else if (!strcmp(acao, "set_brightness") &&
               (!strcmp(dispositivo, "helmet_eyes") || !strcmp(dispositivo, "arc") ||
                !strcmp(dispositivo, "lab_lights"))) {
      cJSON* valor = cJSON_GetObjectItemCaseSensitive(payload, "brightness");
      bool valido = cJSON_IsObject(payload) && valor && !payload->child->next &&
                    cJSON_IsNumber(valor) && valor->valuedouble == valor->valueint &&
                    valor->valueint >= 0 && valor->valueint <= 255;
      bool ok = valido && definirBrilho(dispositivo, (uint8_t)valor->valueint);
      cJSON* dados = cJSON_AddObjectToObject(resposta, "payload");
      if (ok) cJSON_AddNumberToObject(dados, "brightness", valor->valueint);
      cJSON_AddBoolToObject(resposta, "success", ok);
      if (!ok) cJSON_AddStringToObject(resposta, "code", "disabled_or_invalid");
    } else if (!strcmp(acao, "set_text") && !strcmp(dispositivo, "lcd")) {
      cJSON* valor = cJSON_GetObjectItemCaseSensitive(payload, "texto");
      const char* textoLCD = cJSON_GetStringValue(valor);
      bool ok = textoLCDValido(textoLCD) && lcdAtivo;
      if (ok) escreverLCD(textoLCD);
      cJSON* dados = cJSON_AddObjectToObject(resposta, "payload");
      if (ok) cJSON_AddStringToObject(dados, "texto", textoLCD);
      cJSON_AddBoolToObject(resposta, "success", ok);
      if (!ok) cJSON_AddStringToObject(resposta, "code", "disabled_or_invalid");
    } else if (BUZZER_INSTALADO && !strcmp(acao, "beep") && !strcmp(dispositivo, "buzzer")) {
      cJSON* valor = cJSON_GetObjectItemCaseSensitive(payload, "alerta_ms");
      bool ok = cJSON_IsObject(payload) && valor && !payload->child->next &&
                cJSON_IsNumber(valor) && valor->valuedouble == valor->valueint &&
                valor->valueint >= 1 && valor->valueint <= 1000;
      if (ok) tocarBuzzer(1500, (uint16_t)valor->valueint);
      cJSON* dados = cJSON_AddObjectToObject(resposta, "payload");
      if (ok) cJSON_AddNumberToObject(dados, "alerta_ms", valor->valueint);
      cJSON_AddBoolToObject(resposta, "success", ok);
      if (!ok) cJSON_AddStringToObject(resposta, "code", "invalid_duration");
    } else {
      cJSON_AddObjectToObject(resposta, "payload");
      cJSON_AddBoolToObject(resposta, "success", false);
      cJSON_AddStringToObject(resposta, "code", "disabled_or_unsupported");
    }
    enviarJson(resposta, id, true);
  } else {
    cJSON_AddStringToObject(resposta, "type", "error");
    cJSON_AddStringToObject(resposta, "code", "unknown_type");
    enviarJson(resposta, id, false);
  }

  cJSON_Delete(resposta);
  cJSON_Delete(pedido);
}

void configurarSensorAnalogico(uint8_t pino) {
  pinMode(pino, INPUT);
  analogSetPinAttenuation(pino, ADC_11db);
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  Serial.setTimeout(50);

  pinMode(Pino::OLHOS, OUTPUT);
  pinMode(Pino::REATOR, OUTPUT);
  pinMode(Pino::LUZES, OUTPUT);
  digitalWrite(Pino::OLHOS, LOW);
  digitalWrite(Pino::REATOR, LOW);
  digitalWrite(Pino::LUZES, LOW);
  pwmOlhosDisponivel = iniciarPwm(Pino::OLHOS, 0);
  pwmReatorDisponivel = iniciarPwm(Pino::REATOR, 1);
  pwmLuzesDisponivel = iniciarPwm(Pino::LUZES, 2);
  definirBrilho("olhos", 0);
  definirBrilho("reator", 0);
  definirBrilho("luzes", 0);

  pinMode(Pino::TRIG, OUTPUT);
  digitalWrite(Pino::TRIG, LOW);
  pinMode(Pino::ECHO, INPUT);
  if (DHT_INSTALADO) pinMode(Pino::DHT, INPUT_PULLUP);
  configurarSensorAnalogico(Pino::LDR);
  if (KY_INSTALADO) configurarSensorAnalogico(Pino::KY);
  if (BUZZER_INSTALADO) { pinMode(Pino::BUZZER, OUTPUT); digitalWrite(Pino::BUZZER, LOW); }
  if (DHT_INSTALADO) dht.begin();

  if (LCD_INSTALADO) lcd.begin(16, 2);
  escreverLCD("STARK LAB|BANCADA");

  Serial.println();
  Serial.println(F("STARK LAB - FIRMWARE DE BANCADA"));
  Serial.println(F("Baud: 115200 | JSON Lines v1 e comandos pelo Monitor Serial"));
  Serial.println(F("Saidas iniciam em zero; LDR ativo; HC-SR04 desativado."));
  Serial.println(F("Digite ajuda para ver os comandos."));
  Serial.println(F("NOTA: mensagens de estado nao confirmam ligacao fisica."));
}

void loop() {
  if (buzzerAte && (int32_t)(millis() - buzzerAte) >= 0) {
    if (BUZZER_INSTALADO) { noTone(Pino::BUZZER); digitalWrite(Pino::BUZZER, LOW); }
    buzzerAte = 0;
  }
  if (sessaoSerialNegociada && millis() - ultimoPacoteSerialMs > 4000) {
    sessaoSerialNegociada = false;
    definirBrilho("olhos", 0);
    definirBrilho("reator", 0);
    definirBrilho("luzes", 0);
    noTone(Pino::BUZZER);
    digitalWrite(Pino::BUZZER, LOW);
    buzzerAte = 0;
  }

  while (Serial.available() > 0) {
    const int recebido = Serial.read();
    if (recebido == '\n') {
      if (!descartarLinha && tamanhoLinha) {
        linhaSerial[tamanhoLinha] = '\0';
        char* inicio = linhaSerial;
        while (*inicio == ' ' || *inicio == '\r' || *inicio == '\t') ++inicio;
        if (*inicio == '{') processarJson(inicio);
        else comandoTexto(inicio);
      }
      tamanhoLinha = 0;
      descartarLinha = false;
    } else if (recebido != '\r' && !descartarLinha) {
      if (tamanhoLinha < MAX_LINHA) linhaSerial[tamanhoLinha++] = (char)recebido;
      else {
        tamanhoLinha = 0;
        descartarLinha = true;
      }
    }
  }
}
