# Modèles 3D de composants

Fichiers convertis de STEP vers GLB, recentrés et allégés pour l'affichage.

## Bibliothèques KiCad — CC-BY-SA 4.0 (avec l'exception KiCad)

Source : https://gitlab.com/kicad/libraries/kicad-packages3D
Licence : https://creativecommons.org/licenses/by-sa/4.0/legalcode et https://www.kicad.org/libraries/license/
Les fichiers dérivés ci-dessous restent sous cette même licence.

- `esp8266` : RF_Module.3dshapes/WEMOS_D1_mini_light.step
- `capacitor` : Capacitor_THT.3dshapes/CP_Radial_D8.0mm_P3.50mm.step
- `ceramic_cap` : Capacitor_THT.3dshapes/C_Disc_D5.0mm_W2.5mm_P5.00mm.step
- `diode` : Diode_THT.3dshapes/D_DO-41_SOD81_P10.16mm_Horizontal.step
- `transistor` : Package_TO_SOT_THT.3dshapes/TO-92_Inline.step
- `mosfet` : Package_TO_SOT_THT.3dshapes/TO-220-3_Vertical.step
- `dip8` : Package_DIP.3dshapes/DIP-8_W7.62mm.step
- `dip16` : Package_DIP.3dshapes/DIP-16_W7.62mm.step
- `buzzer` : Buzzer_Beeper.3dshapes/Buzzer_12x9.5RM7.6.step
- `dht11` : Sensor.3dshapes/Aosong_DHT11_5.5x12.0_P2.54mm.step
- `lcd1602` : Display.3dshapes/WC1602A.step
- `coin_cell` : Battery.3dshapes/BatteryHolder_Keystone_103_1x20mm.step
- Pièces KiCad intégrées : `USB_C_Receptacle_GCT_USB4105` dans `raspberry_pi_4` et `raspberry_pi_5`,
  `ESP32-WROOM-32E` dans `esp32_devkit`, `Relay_SPDT_SANYOU_SRD` dans `relay_module`.

## Adafruit CAD Parts — licence MIT, © Adafruit Industries

Source : https://github.com/adafruit/Adafruit_CAD_Parts

- `arduino_uno` : 2488 Adafruit Metro 328/2488 Adafruit Metro 328.step
- `switch` : 3221 Toggle Switch/3221 Toggle Switch.step
- `servo` : 2201 Submicro servo/2201 Submicro Servo SG51R.step
- `dc_motor` : 711 DC Toy Motor/711 DC Toy Motor.step
- `gear_motor` : 3777 TT Motor/3777 TT Motor.step
- `bme280` : 2652 Adafruit BME280/Adafruit BME280.step
- `potentiometer` : 562 10K Potentiometer/562 10K Potentiometer.step
- `speaker` : 1313 Speaker 3in 8Ohm 1W/1313 Speaker 3in 8Ohm 1W.step
- `microphone` : 6049 I2S MEMS Microphone/6049 I2S MEMS Microphone.step
- `servo_driver` : 815 Servo Driver 16 Channel/815 Servo Driver 16 Channel.step

`arduino_uno` est la carte Adafruit Metro 328, au format et au brochage de l'Arduino Uno.

## Modèles du projet Jarvis — licence MIT

Tous les autres, assemblés par `scripts/component_models/build.py`. Les cotes sont celles des
composants courants ; ce sont des représentations, pas des plans du fabricant. Raspberry Pi,
Arduino et les autres noms cités appartiennent à leurs propriétaires.
