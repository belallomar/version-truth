import 'package:material_ui/material_ui.dart';

Widget groupedRadios() {
  return RadioGroup<int>(
    groupValue: 1,
    onChanged: (_) {},
    child: const Radio<int>(value: 1),
  );
}
