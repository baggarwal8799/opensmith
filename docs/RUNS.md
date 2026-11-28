# Every measured run

The raw output of every measured run in the README's [Every run](../README.md#every-run) section, unedited except that progress lines are left out. The runs made while building are summarised below, not listed: their output was not kept. The seeded runs were made with an earlier `traffic.py` that printed a lift between −0.5% and 0 as `-0%`; it now prints `+0%`.

## Sample size

2,000 shoppers per run, about 1,000 per group. For 10% against 20% at 5% significance that is over 99% power (about 460 per group would give 99%). The smallest lift it detects with 80% power is +41%, so this design suits only large effects; a realistic +10% lift would need about 15,000 visitors per group.

## Runs made before the design was fixed

While building, with three shops (no .NET yet), `traffic.py` was run many times, mostly with 600 shoppers and often on demos that also held manual clicks and test traffic. Those runs measured lifts between +42% and +114%. One clean 600-shopper run measured +42%, and its 95% interval (−15% to +98%) missed the true +100%; one clean 2,000-shopper run measured +96% (+53% to +140%). A 95% interval is expected to miss about 1 run in 20 whatever the sample size; the 600-shopper runs also had less power (93%) to detect the lift, which is why the measured runs use 2,000. These runs are not in the README's tables because they were not part of the fixed design.

## Repeatability

`--seed` fixes the shoppers' ids, countries and buying dice, so a run is repeatable on the same demo. Flagsmith's split also depends on the environment's key, which is new on every fresh demo, so the exact numbers differ between demos.

## Seeded runs, each on a fresh demo (`traffic.py --visitors 2000 --seed N`)

### seed 1 (headline): `--green-rate 0.20 --blue-rate 0.10`

```
The experiment in Flagsmith: 'Green checkout button' (running)
  hypothesis  A green checkout button gets more purchases than the blue one
  flag        checkout_cta, 100% of visitors enrolled: control = blue 50%, green = green 50%
  metric      purchase, should increase, from $flag_exposure and purchase events
Sending 2000 simulated shoppers (run seed1) through Node.js, Python, Go, .NET...

What the shops saw (sent through OpenSmith):
  shop      variant  visitors  bought
  Node.js   control       256      30
  Node.js   green         244      51
  Python    control       245      25
  Python    green         255      56
  Go        control       238      25
  Go        green         262      50
  .NET      control       247      26
  .NET      green         253      61

What Flagsmith Experimentation reports for 'Green checkout button':
  control    986 visitors   106 purchases  (10.8%)
  green     1014 visitors   218 purchases  (21.5%)
  green: lift +100% (95% credible interval +57% to +143%), chance to beat control over 99.9%

The simulated shoppers buy 20% of the time on green and 10% on blue: a true lift of +100%.
Flagsmith measured +100%; the true value is inside its 95% credible interval.

Flagsmith counted exactly the 2000 visitors and 324 purchases this run sent.
```

### seed 2: `--green-rate 0.20 --blue-rate 0.10`

```
The experiment in Flagsmith: 'Green checkout button' (running)
  hypothesis  A green checkout button gets more purchases than the blue one
  flag        checkout_cta, 100% of visitors enrolled: control = blue 50%, green = green 50%
  metric      purchase, should increase, from $flag_exposure and purchase events
Sending 2000 simulated shoppers (run seed2) through Node.js, Python, Go, .NET...

What the shops saw (sent through OpenSmith):
  shop      variant  visitors  bought
  Node.js   control       255      35
  Node.js   green         245      51
  Python    control       238      28
  Python    green         262      68
  Go        control       262      29
  Go        green         238      45
  .NET      control       239      23
  .NET      green         261      56

What Flagsmith Experimentation reports for 'Green checkout button':
  control    994 visitors   115 purchases  (11.6%)
  green     1006 visitors   220 purchases  (21.9%)
  green: lift +89% (95% credible interval +50% to +128%), chance to beat control over 99.9%

The simulated shoppers buy 20% of the time on green and 10% on blue: a true lift of +100%.
Flagsmith measured +89%; the true value is inside its 95% credible interval.

Flagsmith counted exactly the 2000 visitors and 335 purchases this run sent.
```

### seed 3: `--green-rate 0.20 --blue-rate 0.10`

```
The experiment in Flagsmith: 'Green checkout button' (running)
  hypothesis  A green checkout button gets more purchases than the blue one
  flag        checkout_cta, 100% of visitors enrolled: control = blue 50%, green = green 50%
  metric      purchase, should increase, from $flag_exposure and purchase events
Sending 2000 simulated shoppers (run seed3) through Node.js, Python, Go, .NET...

What the shops saw (sent through OpenSmith):
  shop      variant  visitors  bought
  Node.js   control       234      20
  Node.js   green         266      39
  Python    control       229      22
  Python    green         271      48
  Go        control       250      31
  Go        green         250      39
  .NET      control       243      24
  .NET      green         257      56

What Flagsmith Experimentation reports for 'Green checkout button':
  control    956 visitors    97 purchases  (10.1%)
  green     1044 visitors   182 purchases  (17.4%)
  green: lift +72% (95% credible interval +32% to +111%), chance to beat control over 99.9%

The simulated shoppers buy 20% of the time on green and 10% on blue: a true lift of +100%.
Flagsmith measured +72%; the true value is inside its 95% credible interval.

Flagsmith counted exactly the 2000 visitors and 279 purchases this run sent.
```

### seed 4: `--green-rate 0.20 --blue-rate 0.10`

```
The experiment in Flagsmith: 'Green checkout button' (running)
  hypothesis  A green checkout button gets more purchases than the blue one
  flag        checkout_cta, 100% of visitors enrolled: control = blue 50%, green = green 50%
  metric      purchase, should increase, from $flag_exposure and purchase events
Sending 2000 simulated shoppers (run seed4) through Node.js, Python, Go, .NET...

What the shops saw (sent through OpenSmith):
  shop      variant  visitors  bought
  Node.js   control       267      24
  Node.js   green         233      46
  Python    control       258      23
  Python    green         242      49
  Go        control       241      22
  Go        green         259      48
  .NET      control       257      26
  .NET      green         243      56

What Flagsmith Experimentation reports for 'Green checkout button':
  control   1023 visitors    95 purchases  (9.3%)
  green      977 visitors   199 purchases  (20.4%)
  green: lift +119% (95% credible interval +69% to +169%), chance to beat control over 99.9%

The simulated shoppers buy 20% of the time on green and 10% on blue: a true lift of +100%.
Flagsmith measured +119%; the true value is inside its 95% credible interval.

Flagsmith counted exactly the 2000 visitors and 294 purchases this run sent.
```

### seed 5: `--green-rate 0.20 --blue-rate 0.10`

```
The experiment in Flagsmith: 'Green checkout button' (running)
  hypothesis  A green checkout button gets more purchases than the blue one
  flag        checkout_cta, 100% of visitors enrolled: control = blue 50%, green = green 50%
  metric      purchase, should increase, from $flag_exposure and purchase events
Sending 2000 simulated shoppers (run seed5) through Node.js, Python, Go, .NET...

What the shops saw (sent through OpenSmith):
  shop      variant  visitors  bought
  Node.js   control       235      25
  Node.js   green         265      61
  Python    control       266      23
  Python    green         234      53
  Go        control       249      26
  Go        green         251      47
  .NET      control       258      26
  .NET      green         242      48

What Flagsmith Experimentation reports for 'Green checkout button':
  control   1008 visitors   100 purchases  (9.9%)
  green      992 visitors   209 purchases  (21.1%)
  green: lift +112% (95% credible interval +65% to +159%), chance to beat control over 99.9%

The simulated shoppers buy 20% of the time on green and 10% on blue: a true lift of +100%.
Flagsmith measured +112%; the true value is inside its 95% credible interval.

Flagsmith counted exactly the 2000 visitors and 309 purchases this run sent.
```

### A/A seed 1: `--green-rate 0.10 --blue-rate 0.10`

```
The experiment in Flagsmith: 'Green checkout button' (running)
  hypothesis  A green checkout button gets more purchases than the blue one
  flag        checkout_cta, 100% of visitors enrolled: control = blue 50%, green = green 50%
  metric      purchase, should increase, from $flag_exposure and purchase events
Sending 2000 simulated shoppers (run seed1) through Node.js, Python, Go, .NET...

What the shops saw (sent through OpenSmith):
  shop      variant  visitors  bought
  Node.js   control       247      31
  Node.js   green         253      26
  Python    control       249      28
  Python    green         251      26
  Go        control       252      23
  Go        green         248      28
  .NET      control       254      32
  .NET      green         246      25

What Flagsmith Experimentation reports for 'Green checkout button':
  control   1002 visitors   114 purchases  (11.4%)
  green      998 visitors   105 purchases  (10.5%)
  green: lift -8% (95% credible interval -31% to +16%), chance to beat control 26.2%

The simulated shoppers buy 10% of the time on green and 10% on blue: a true lift of +0%.
Flagsmith measured -8%; the true value is inside its 95% credible interval.

Flagsmith counted exactly the 2000 visitors and 219 purchases this run sent.
```

### A/A seed 2: `--green-rate 0.10 --blue-rate 0.10`

```
The experiment in Flagsmith: 'Green checkout button' (running)
  hypothesis  A green checkout button gets more purchases than the blue one
  flag        checkout_cta, 100% of visitors enrolled: control = blue 50%, green = green 50%
  metric      purchase, should increase, from $flag_exposure and purchase events
Sending 2000 simulated shoppers (run seed2) through Node.js, Python, Go, .NET...

What the shops saw (sent through OpenSmith):
  shop      variant  visitors  bought
  Node.js   control       248      24
  Node.js   green         252      36
  Python    control       258      36
  Python    green         242      32
  Go        control       237      29
  Go        green         263      21
  .NET      control       265      27
  .NET      green         235      25

What Flagsmith Experimentation reports for 'Green checkout button':
  control   1008 visitors   116 purchases  (11.5%)
  green      992 visitors   114 purchases  (11.5%)
  green: lift -0% (95% credible interval -24% to +24%), chance to beat control 49.6%

The simulated shoppers buy 10% of the time on green and 10% on blue: a true lift of +0%.
Flagsmith measured -0%; the true value is inside its 95% credible interval.

Flagsmith counted exactly the 2000 visitors and 230 purchases this run sent.
```

### A/A seed 3: `--green-rate 0.10 --blue-rate 0.10`

```
The experiment in Flagsmith: 'Green checkout button' (running)
  hypothesis  A green checkout button gets more purchases than the blue one
  flag        checkout_cta, 100% of visitors enrolled: control = blue 50%, green = green 50%
  metric      purchase, should increase, from $flag_exposure and purchase events
Sending 2000 simulated shoppers (run seed3) through Node.js, Python, Go, .NET...

What the shops saw (sent through OpenSmith):
  shop      variant  visitors  bought
  Node.js   control       237      22
  Node.js   green         263      20
  Python    control       254      20
  Python    green         246      25
  Go        control       237      23
  Go        green         263      25
  .NET      control       255      25
  .NET      green         245      26

What Flagsmith Experimentation reports for 'Green checkout button':
  control    983 visitors    90 purchases  (9.2%)
  green     1017 visitors    96 purchases  (9.4%)
  green: lift +3% (95% credible interval -25% to +31%), chance to beat control 58.5%

The simulated shoppers buy 10% of the time on green and 10% on blue: a true lift of +0%.
Flagsmith measured +3%; the true value is inside its 95% credible interval.

Flagsmith counted exactly the 2000 visitors and 186 purchases this run sent.
```

## 40 runs, each a new Flagsmith experiment (`calibrate.py`)

These were made with a version of `calibrate.py` that compared Flagsmith's counts with what was sent but printed only the verdict; the current version also prints both sets of counts for each run.

### `python3 scripts/calibrate.py --runs 20 --first-seed 1001 --green-rate 0.2 --blue-rate 0.1`

```
20 runs of 2000 shoppers; green buys 20%, blue 10% (true lift +100%)
 seed   lift       95% interval  beats control  truth inside  counts exact
 1001  +125%      +75% to +176%         100.0%           yes           yes
 1002  +114%      +63% to +166%         100.0%           yes           yes
 1003   +94%      +49% to +139%         100.0%           yes           yes
 1004   +98%      +54% to +143%         100.0%           yes           yes
 1005  +110%      +63% to +156%         100.0%           yes           yes
 1006  +114%      +68% to +160%         100.0%           yes           yes
 1007  +138%      +82% to +194%         100.0%           yes           yes
 1008   +74%      +37% to +111%         100.0%           yes           yes
 1009   +81%      +40% to +123%         100.0%           yes           yes
 1010   +99%      +54% to +145%         100.0%           yes           yes
 1011   +99%      +55% to +142%         100.0%           yes           yes
 1012   +82%      +43% to +120%         100.0%           yes           yes
 1013   +91%      +51% to +131%         100.0%           yes           yes
 1014  +112%      +65% to +158%         100.0%           yes           yes
 1015  +124%      +71% to +177%         100.0%           yes           yes
 1016  +117%      +68% to +167%         100.0%           yes           yes
 1017  +115%      +66% to +164%         100.0%           yes           yes
 1018   +98%      +54% to +143%         100.0%           yes           yes
 1019  +119%      +69% to +170%         100.0%           yes           yes
 1020  +105%      +60% to +151%         100.0%           yes           yes
true lift inside the 95% interval: 20 of 20 (100%, 95% interval 84% to 100%)
Flagsmith counted exactly what was sent: 20 of 20 (100%, 95% interval 84% to 100%)
green called the winner (chance to beat control > 95%): 20 of 20 (100%, 95% interval 84% to 100%)
```

### `python3 scripts/calibrate.py --runs 20 --first-seed 2001 --green-rate 0.1 --blue-rate 0.1`

```
20 runs of 2000 shoppers; green buys 10%, blue 10% (true lift +0%)
 seed   lift       95% interval  beats control  truth inside  counts exact
 2001    +6%       -24% to +35%          64.8%           yes           yes
 2002   -36%       -55% to -18%           0.0%            NO           yes
 2003   +24%        -9% to +58%          92.1%           yes           yes
 2004    +2%       -24% to +28%          56.1%           yes           yes
 2005    +4%       -24% to +31%          60.4%           yes           yes
 2006   -17%        -38% to +3%           4.8%           yes           yes
 2007   -19%        -41% to +2%           3.5%           yes           yes
 2008   +17%       -13% to +47%          86.2%           yes           yes
 2009   +13%       -16% to +43%          81.8%           yes           yes
 2010    +8%       -23% to +39%          68.7%           yes           yes
 2011   +16%       -14% to +47%          85.2%           yes           yes
 2012   +25%        -8% to +59%          93.0%           yes           yes
 2013   +34%        -4% to +71%          96.2%           yes           yes
 2014    -5%       -31% to +21%          36.0%           yes           yes
 2015   +16%       -13% to +45%          86.0%           yes           yes
 2016    +5%       -23% to +33%          63.5%           yes           yes
 2017   -15%        -39% to +8%           9.7%           yes           yes
 2018   -20%        -40% to +1%           2.8%           yes           yes
 2019    -6%       -29% to +17%          31.0%           yes           yes
 2020    -3%       -30% to +24%          41.3%           yes           yes
true lift inside the 95% interval: 19 of 20 (95%, 95% interval 76% to 99%)
Flagsmith counted exactly what was sent: 20 of 20 (100%, 95% interval 84% to 100%)
green called the winner (chance to beat control > 95%): 1 of 20 (5%, 95% interval 1% to 24%)
```
