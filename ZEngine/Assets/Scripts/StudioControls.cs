#nullable enable
using System;
using System.Linq;
using ZEngine.UIElements;

// A row of buttons that shows every option of a setting at once and marks the current one.
internal sealed class ChoiceGroup
{
    readonly Button[] buttons;

    internal ChoiceGroup(VisualElement root,string container,string[] labels,Action<int> pick)
    {
        var parent=root.Q<VisualElement>(container)!;
        buttons=labels.Select((label,i)=>{
            var button=new Button{name=container+i,text=label};
            button.clicked+=()=>pick(i);
            parent.Add(button);
            return button;
        }).ToArray();
    }

    // An index outside the list leaves nothing marked.
    internal void Show(int index)
    {
        for(int i=0;i<buttons.Length;i++) buttons[i].EnableInClassList("selected",i==index);
    }
}

// A button for an action that discards work: while there is something to lose,
// the first press asks and only the second one acts.
internal sealed class ConfirmButton
{
    const float Patience=4;
    readonly Button button;
    readonly string caption;
    float remaining;

    internal ConfirmButton(Button button,string question,Func<bool> atRisk,Action action)
    {
        this.button=button;
        caption=button.text;
        button.clicked+=()=>{
            if(remaining<=0 && atRisk()){
                remaining=Patience;
                button.text=question;
                button.AddToClassList("armed");
                return;
            }
            Disarm();
            action();
        };
    }

    internal void Tick(float seconds)
    {
        if(remaining<=0) return;
        remaining-=seconds;
        if(remaining<=0) Disarm();
    }

    internal void Disarm()
    {
        remaining=0;
        button.text=caption;
        button.RemoveFromClassList("armed");
    }
}
