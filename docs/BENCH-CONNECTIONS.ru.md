# Соединения стенда MYBOX на V2

Одноимённые порты соединяются по сигналам. Здесь указаны номера контактов PCB; ориентацию корпуса разъёма сверять по обозначению контакта 1. GND общий, выходы питания двух плат не объединяются.

UART: TX/RX и RTS/CTS перекрещиваются внутри кабеля. ADC, видеотракт, зуммер, USB и SWD подключаются к внешнему источнику или аксессуару, а не к одноимённому выходу тестера.

Для I²C подключается только одна пара SCL/SDA за раз. Это позволяет проверить каждый разъём отдельно.

## Проверяемая V2 и V2 Vib

У этих ревизий одинаковые внешние сигнальные соединения основной платы. На Vib J19 занят сенсорным модулем.

Подписи в первом столбце относятся к PCB Mini rev1.2 на коммите `cbc62c2a53b8e8c3570b72843d051dba957c19fe` ветки `MINI` и её шелкографии. `SERIAL1/2/5` обозначают логические порты профиля диагностики. Если надписи экземпляра расходятся с этой таблицей, сверяйте положение и сигналы по его ревизии PCB.

GPS1 / Ser5 — длинное 10-контактное гнездо с TX1/RX1. Telem3 / Ser3 — отдельное 4-контактное гнездо AUX с TX3/RX3. В руководстве Mini rev1.2 стр. 2 и 3 используют «SERIAL5» для обоих гнёзд. Стр. 4 сообщает, что I²C4 у GPS2 в этой ревизии не работает. Неуспешная проверка обмена на экземпляре не устанавливает неисправность детали.

| Узел | Проверяемая плата | V2 тестер или прибор | Проверка |
|---|---|---|---|
| Telem2 / Ser2, на обратной стороне у торца | J13/2 TX · PD5 | J13/3 RX · PD6 | USART2 SERIAL1 ↔ USART2 SERIAL1 |
| Telem2 / Ser2 | J13/3 RX · PD6 | J13/2 TX · PD5 | USART2 SERIAL1 ↔ USART2 SERIAL1 |
| Telem2 / Ser2 | J13/5 RTS · PD4 | J13/4 CTS · PD3 | USART2 SERIAL1 ↔ USART2 SERIAL1 |
| Telem2 / Ser2 | J13/4 CTS · PD3 | J13/5 RTS · PD4 | USART2 SERIAL1 ↔ USART2 SERIAL1 |
| Telem1 / Ser1, боковое гнездо на обратной стороне | J7/2 TX · PE8 | J7/3 RX · PE7 | UART7 SERIAL2 ↔ UART7 SERIAL2 |
| Telem1 / Ser1 | J7/3 RX · PE7 | J7/2 TX · PE8 | UART7 SERIAL2 ↔ UART7 SERIAL2 |
| Telem1 / Ser1 | J7/5 RTS · PE9 | J7/4 CTS · PE10 | UART7 SERIAL2 ↔ UART7 SERIAL2 |
| Telem1 / Ser1 | J7/4 CTS · PE10 | J7/5 RTS · PE9 | UART7 SERIAL2 ↔ UART7 SERIAL2 |
| GPS1 / Ser5 — последовательный порт | J4/2 TX · PA9 | J4/3 RX · PA10 | USART1 SERIAL3 ↔ USART1 SERIAL3 |
| GPS1 / Ser5 — последовательный порт | J4/3 RX · PA10 | J4/2 TX · PA9 | USART1 SERIAL3 ↔ USART1 SERIAL3 |
| GPS2 / Ser4 — последовательный порт | J11/2 TX · PE1 | J11/3 RX · PE0 | UART8 SERIAL4 ↔ UART8 SERIAL4 |
| GPS2 / Ser4 — последовательный порт | J11/3 RX · PE0 | J11/2 TX · PE1 | UART8 SERIAL4 ↔ UART8 SERIAL4 |
| Telem3 / Ser3 — AUX, отдельное 4-контактное гнездо | J14/2 TX · PD8 | J14/3 RX · PD9 | USART3 SERIAL5 ↔ USART3 SERIAL5 |
| Telem3 / Ser3 — AUX | J14/3 RX · PD9 | J14/2 TX · PD8 | USART3 SERIAL5 ↔ USART3 SERIAL5 |
| PWM1 | J10/14 · PB14 | J10/14 · PB14 | GPIO IRQ по одному каналу |
| PWM2 | J10/13 · PB15 | J10/13 · PB15 | GPIO IRQ по одному каналу |
| PWM3 | J10/12 · PD13 | J10/12 · PD13 | GPIO IRQ по одному каналу |
| PWM4 | J10/11 · PD14 | J10/11 · PD14 | GPIO IRQ по одному каналу |
| PWM5 | J10/10 · PD15 | J10/10 · PD15 | GPIO IRQ по одному каналу |
| PWM6 | J10/9 · PC6 | J10/9 · PC6 | GPIO IRQ по одному каналу |
| PWM7 | J10/8 · PC7 | J10/8 · PC7 | GPIO IRQ по одному каналу |
| PWM8 | J10/7 · PA3 | J10/7 · PA3 | GPIO IRQ по одному каналу |
| PWM9 | J10/6 · PA2 | J10/6 · PA2 | GPIO IRQ по одному каналу |
| PWM10 | J10/5 · PA1 | J10/5 · PA1 | GPIO IRQ по одному каналу |
| PWM11 | J10/4 · PA0 | J10/4 · PA0 | GPIO IRQ по одному каналу |
| PWM12 | J10/3 · PE6 | J10/3 · PE6 | GPIO IRQ по одному каналу |
| PWM13 | J10/2 · PE5 | J10/2 · PE5 | GPIO IRQ по одному каналу |
| RCIN — вход приёмника на краю гребёнки PWM | J10/1 · PB3 | J10/1 · PB3 | Тестер → полётник |
| CAN1 | J16/2 CANH | J16/2 CANH | Только указанная CAN, согласование по концам |
| CAN1 | J16/3 CANL | J16/3 CANL | Только указанная CAN, согласование по концам |
| CAN2 — рядом с USB-C на обратной стороне | J17/2 CANH | J17/2 CANH | Только указанная CAN, согласование по концам |
| CAN2 | J17/3 CANL | J17/3 CANL | Только указанная CAN, согласование по концам |
| GPS1 — шина I²C | J4/4 SCL | J4/4 SCL | I2C2 master ↔ I2C2 slave; одна ветвь |
| GPS1 — шина I²C | J4/5 SDA | J4/5 SDA | I2C2 master ↔ I2C2 slave; одна ветвь |
| I²C2 — отдельное гнездо | J5/2 SCL | J5/2 SCL | I2C2 master ↔ I2C2 slave; одна ветвь |
| I²C2 — отдельное гнездо | J5/3 SDA | J5/3 SDA | I2C2 master ↔ I2C2 slave; одна ветвь |
| GPS2 — шина I²C | J11/4 SCL | J11/4 SCL | I2C4 master ↔ I2C4 slave; одна ветвь |
| GPS2 — шина I²C | J11/5 SDA | J11/5 SDA | I2C4 master ↔ I2C4 slave; одна ветвь |
| voltage | J1/3 · PC0 | Внешний источник → вход DUT | Показ напряжения, без автоматического PASS |
| current | J1/4 · PC1 | Внешний источник → вход DUT | Показ напряжения, без автоматического PASS |
| pressure | J12/2 · PC4 | Внешний источник → вход DUT | Показ напряжения, без автоматического PASS |
| rssi | J12/3 · PC5 | Внешний источник → вход DUT | Показ напряжения, без автоматического PASS |
| SAFETY | J4/6 · PE3 | Кнопка safety на DUT | Агент фиксирует отпускание, нажатие и отпускание; к тестеру не подключать |
| SAFETY_LED | J4/7 · PE2 | LED штатного safety-модуля на DUT | Наблюдение оператора, окно 30 с; к тестеру не подключать |
| BUZZER | J4/9 | Штатный зуммер | Звук и при необходимости осциллограф |
| video_in | J3/2 | Камера CVBS | Подтверждение оператором |
| video_out | J2/2 | Экран CVBS | Подтверждение оператором |
| USB | J6 | ПК, отдельный USB-кабель | Отдельно от измерения тока нагрева |
| SWD | J18 | SWD-программатор | SWCLK 2, SWDIO 3, GND 4, VREF 1 |

## Проверяемая V1

| Узел | Проверяемая плата | V2 тестер или прибор | Проверка |
|---|---|---|---|
| Телеметрия 1 | J13/2 TX · PD5 | J13/3 RX · PD6 | USART2 SERIAL2 ↔ USART2 SERIAL1 |
| Телеметрия 1 | J13/3 RX · PD6 | J13/2 TX · PD5 | USART2 SERIAL2 ↔ USART2 SERIAL1 |
| Телеметрия 1 | J13/5 RTS · PD4 | J13/4 CTS · PD3 | USART2 SERIAL2 ↔ USART2 SERIAL1 |
| Телеметрия 1 | J13/4 CTS · PD3 | J13/5 RTS · PD4 | USART2 SERIAL2 ↔ USART2 SERIAL1 |
| Телеметрия 2 | J7/2 TX · PE8 | J7/3 RX · PE7 | UART7 SERIAL1 ↔ UART7 SERIAL2 |
| Телеметрия 2 | J7/3 RX · PE7 | J7/2 TX · PE8 | UART7 SERIAL1 ↔ UART7 SERIAL2 |
| Телеметрия 2 | J7/5 RTS · PE9 | J7/4 CTS · PE10 | UART7 SERIAL1 ↔ UART7 SERIAL2 |
| Телеметрия 2 | J7/4 CTS · PE10 | J7/5 RTS · PE9 | UART7 SERIAL1 ↔ UART7 SERIAL2 |
| GPS1 — последовательный порт | J4/2 TX · PB9 | J4/3 RX · PA10 | UART4 SERIAL3 ↔ USART1 SERIAL3 |
| GPS1 — последовательный порт | J4/3 RX · PB8 | J4/2 TX · PA9 | UART4 SERIAL3 ↔ USART1 SERIAL3 |
| GPS2 — последовательный порт | J11/2 TX · PE1 | J11/3 RX · PE0 | UART8 SERIAL4 ↔ UART8 SERIAL4 |
| GPS2 — последовательный порт | J11/3 RX · PE0 | J11/2 TX · PE1 | UART8 SERIAL4 ↔ UART8 SERIAL4 |
| Дополнительный последовательный порт (AUX) | J14/2 TX · PA9 | J14/3 RX · PD9 | USART1 SERIAL5 ↔ USART3 SERIAL5 |
| Дополнительный последовательный порт (AUX) | J14/3 RX · PA10 | J14/2 TX · PD8 | USART1 SERIAL5 ↔ USART3 SERIAL5 |
| PWM1 | J10/15 · PB4 | J10/14 · PB14 | GPIO IRQ по одному каналу |
| PWM2 | J10/14 · PB5 | J10/13 · PB15 | GPIO IRQ по одному каналу |
| PWM3 | J10/13 · PC7 | J10/12 · PD13 | GPIO IRQ по одному каналу |
| PWM4 | J10/12 · PC6 | J10/11 · PD14 | GPIO IRQ по одному каналу |
| PWM5 | J10/11 · PD15 | J10/10 · PD15 | GPIO IRQ по одному каналу |
| PWM6 | J10/10 · PD14 | J10/9 · PC6 | GPIO IRQ по одному каналу |
| PWM7 | J10/9 · PE5 | J10/8 · PC7 | GPIO IRQ по одному каналу |
| PWM8 | J10/8 · PE6 | J10/7 · PA3 | GPIO IRQ по одному каналу |
| PWM9 | J10/7 · PE14 | J10/6 · PA2 | GPIO IRQ по одному каналу |
| PWM10 | J10/6 · PE13 | J10/5 · PA1 | GPIO IRQ по одному каналу |
| PWM11 | J10/5 · PE11 | J10/4 · PA0 | GPIO IRQ по одному каналу |
| PWM12 | J10/4 · PA0 | J10/3 · PE6 | GPIO IRQ по одному каналу |
| PWM13 | J10/3 · PA1 | J10/2 · PE5 | GPIO IRQ по одному каналу |
| PWM14 | J10/2 · PA2 | — | Вручную осциллографом |
| RCIN — вход приёмника на краю гребёнки PWM | J10/1 · PA3 | J10/1 · PB3 | Тестер генерирует, DUT принимает |
| CAN1 | J16/2 CANH | J16/2 CANH | Только указанная CAN, согласование по концам |
| CAN1 | J16/3 CANL | J16/3 CANL | Только указанная CAN, согласование по концам |
| CAN2 | J17/2 CANH | J17/2 CANH | Только указанная CAN, согласование по концам |
| CAN2 | J17/3 CANL | J17/3 CANL | Только указанная CAN, согласование по концам |
| GPS1 — шина I²C | J4/4 SCL | J4/4 SCL | I2C2 master ↔ I2C2 slave; одна ветвь |
| GPS1 — шина I²C | J4/5 SDA | J4/5 SDA | I2C2 master ↔ I2C2 slave; одна ветвь |
| I²C2 — отдельное гнездо | J5/2 SCL | J5/2 SCL | I2C2 master ↔ I2C2 slave; одна ветвь |
| I²C2 — отдельное гнездо | J5/3 SDA | J5/3 SDA | I2C2 master ↔ I2C2 slave; одна ветвь |
| GPS2 — шина I²C | J11/4 SCL | J11/4 SCL | I2C2 master ↔ I2C4 slave; одна ветвь |
| GPS2 — шина I²C | J11/5 SDA | J11/5 SDA | I2C2 master ↔ I2C4 slave; одна ветвь |
| voltage | J1/3 · PC0 | Внешний источник → вход DUT | Показ напряжения, без автоматического PASS |
| current | J1/4 · PC1 | Внешний источник → вход DUT | Показ напряжения, без автоматического PASS |
| pressure | J12/2 · PC4 | Внешний источник → вход DUT | Показ напряжения, без автоматического PASS |
| rssi | J12/3 · PC5 | Внешний источник → вход DUT | Показ напряжения, без автоматического PASS |
| SAFETY | J4/6 · PE3 | Кнопка safety на DUT | Нажатие и отпускание, к тестеру не подключать |
| SAFETY_LED | J4/7 · PE2 | LED safety-модуля DUT | Визуальная проверка, к тестеру не подключать |
| BUZZER | J4/9 | Штатный зуммер | Звук и при необходимости осциллограф |
| video_in | J3/2 | Камера CVBS | Подтверждение оператором |
| video_out | J2/2 | Экран CVBS | Подтверждение оператором |
| USB | J6 | ПК, отдельный USB-кабель | Отдельно от измерения тока нагрева |
| SWD | J18 | SWD-программатор | SWCLK 2, SWDIO 3, GND 4, VREF 1 |

## Питание и земли

| Цепь | V1 | V2 и V2 Vib |
|---|---|---|
| J1/5 | +5 В | +12 В |
| J1/6 | +5 В | +5 В |
| J1/3 | BATT_V_S, ADC | BATT_V_S, ADC |
| J1/4 | BATT_C_S, ADC | BATT_C_S, ADC |
| J1/1,2,7,8 | Земля по схеме V1 | Земля |
| J8 | GND ряда PWM | GND ряда PWM |
| J9 | V_PWM, к питанию тестера не объединять | V_PWM, к питанию тестера не объединять |

В сигнальных UART/I²C/CAN жгутах контакт +5_PERIPH оставляем неподключённым. На J4 также не объединяем контакт 8 с 3V3 другой платы. Камера, экран, зуммер и safety питаются по своим штатным схемам.

Исходные HWDEF сохранены в sources. V1 PCB: git d77c0b5; V2 PCB: текущий MYBOX_H743.PcbDoc. Машиночитаемая таблица и контрольные суммы: wiring.json.

В реализации тестера 0.3 PWM измеряется последовательным GPIO IRQ. Возможные таймеры из первоначального плана не назначаются текущим драйвером. Подробности текущей версии: BENCH-0.3.ru.md.
