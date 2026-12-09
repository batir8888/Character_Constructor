#nullable enable
using System;
using System.Linq;
using ZEngine.UIElements;

// The "Посадка" block of the "Одежда" page: sliders that adjust the cut of the garments currently worn.
internal sealed class GarmentSliders
{
    static string Caption(string name) => name switch
    {
        "Подъём низа над бедром.L" => "Подъём низа: левое бедро",
        "Подъём низа над бедром.R" => "Подъём низа: правое бедро",
        _ => name
    };

    sealed class Row
    {
        internal readonly string Name;
        internal readonly VisualElement Element = new();
        readonly Label reading = new();
        readonly Slider slider = new();
        readonly Button reset = new() { text = "Сброс" };
        readonly CharacterShapes shapes;

        internal Row(string name, CharacterShapes shapes, Action<string, float> edit, string prefix = "")
        {
            Name = name;
            this.shapes = shapes;
            Element.AddToClassList("adjustRow");
            var line = new VisualElement();
            line.AddToClassList("adjustLine");
            var caption = new Label(Caption(name));
            caption.AddToClassList("adjustName");
            reading.AddToClassList("adjustValue");
            reset.name = prefix + "reset_" + name;
            reset.AddToClassList("reset");
            slider.name = prefix + "weight_" + name;
            slider.AddToClassList("adjustSlider");
            slider.lowValue = 0;
            slider.highValue = 1;
            line.Add(caption);
            line.Add(reading);
            line.Add(reset);
            Element.Add(line);
            Element.Add(slider);
            slider.RegisterValueChangedCallback<float>(e =>
            {
                edit(name, e.newValue);
                ShowReading();
            });
            reset.clicked += () =>
            {
                edit(name, CharacterShapes.Default(name));
                Sync();
            };
        }

        internal void Sync()
        {
            slider.SetValueWithoutNotify(shapes.Value(Name));
            ShowReading();
        }

        void ShowReading()
        {
            bool changed = MathF.Abs(shapes.Value(Name) - CharacterShapes.Default(Name)) > .005f;
            reading.text = (int)MathF.Round(shapes.Value(Name) * 100) + " %";
            reset.visible = changed;
            Element.EnableInClassList("changed", changed);
        }
    }

    readonly CharacterShapes shapes;
    readonly VisualElement block;
    readonly VisualElement host;
    readonly Row[] rows;

    internal GarmentSliders(VisualElement block, VisualElement listContainer, CharacterShapes shapes,
        Action<string, float> edit, string prefix = "")
    {
        this.shapes = shapes;
        this.block = block;
        host = new VisualElement();
        host.AddToClassList("block");
        rows = shapes.Adjustments.Select(name => new Row(name, shapes, edit, prefix)).ToArray();
        foreach (var row in rows) host.Add(row.Element);
        listContainer.Add(host);
    }

    internal void SetHostVisible(bool visible) =>
        host.style.display = visible ? DisplayStyle.Flex : DisplayStyle.None;

    // A slider is offered while one of the garments worn has its key.
    internal bool Show(string[] worn)
    {
        bool any = false;
        foreach (var row in rows)
        {
            bool shown = worn.Any(item => shapes.Has(item, row.Name));
            row.Element.style.display = shown ? DisplayStyle.Flex : DisplayStyle.None;
            any |= shown;
        }
        block.style.display = any ? DisplayStyle.Flex : DisplayStyle.None;
        return any;
    }

    // Rereads the values after the whole look has changed.
    internal void Sync()
    {
        foreach (var row in rows) row.Sync();
    }
}
