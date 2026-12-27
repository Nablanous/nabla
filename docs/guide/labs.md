# Labs

With Labs, you run AI models on your own computer and teach them your own jobs. These models need no account and no key, and they cost nothing per use. Open **Labs** at the top of **Agent Hub**.

<p align="center"><img src="../assets/labs-models.png" alt="Labs with three models on this computer: two are on and one is off" width="100%"></p>

## Get a model

1. In **Labs**, select **Add model**. Labs suggests models that fit this computer, some for agents and some for one job.
2. Select **Get** beside the one you want. Its size is next to it. For the first model, Labs also asks to download the free program that runs models.
3. Wait for the download. If you stop it, it continues later from the same point. When it is done, the model turns on.

Looking for another model? Type its name to search Hugging Face, or paste a link. If you already have a model file (GGUF), Labs lists it or takes its path.

Models from Ollama, LM Studio, llama.cpp and vLLM do not need Labs. You find them in **Agent Hub › Providers**.

## Use it

Select a model to open its page.

<p align="center"><img src="../assets/labs-model.png" alt="The page of a model with Make agent, Make tool, Try it and Tool use" width="100%"></p>

- **Make agent** makes an [agent](agents.md) that runs on this model. It works in Chat, teams and routines.
- **Make tool** gives the model one job, such as sorting messages. Your other agents can then use it.
- **Try it** sends the model one question. Nothing is saved.
- **Test** beside **Tool use** checks whether the model can use tools well enough to be an agent. If it cannot, it works better as a tool.

The switch turns a model on or off. A model that is on takes memory while it works. The models you leave on start again with Nabla.

## Teach a model your job

**Train** teaches a small model one job from your own examples.

1. Select **Train**, then **New training**.
2. Add a file with questions and the answers you want: a spreadsheet saved as CSV with the columns `prompt` and `answer`, or JSON with one example per line. You need at least 10 examples. 50 or more work better.
3. Choose the model to start from, name yours and say what it does.
4. Select **Start training**. The first time, Labs shows what else it has to download.

You can stop and continue later. Labs keeps some of your examples aside and shows how the model answers them before and after the training. You find the finished model in **Models**.

## Run models on another computer

If this computer is too small, a Linux computer can run the model for you.

1. Select **Computers**, then **Add computer**. Choose **My own computer** or a company that rents them, such as RunPod, Lambda or Google Cloud.
2. Copy the **Key** and add it where the step tells you to. Labs signs in with it, so it never needs your password.
3. Paste the address and select **Connect**. Labs asks once whether it is the right computer.

The computer needs Ubuntu 22.04 or newer, and you do not have to install anything on it. To move a model there, open the model's page and select **Move…** beside **Runs on**. Its agents and tools keep working.

**A rented computer costs money until you delete it at the company.** Labs never rents, turns off or deletes one. Removing it from Labs does not stop the cost either.

## Good to know

- Without a graphics card, models answer slowly and training takes much longer.
- What you ask a model on this computer stays here. What you ask a model on another computer goes to that computer.
- A chat with one of these models keeps its first words as its title, because no other AI reads the chat to name it. **Regenerate title** in the chat's menu asks the model itself. A branch that Nabla makes for the chat is named after those words too.
- Models can be many gigabytes. They are in `%LOCALAPPDATA%\Nabla\labs`. **⋯ › Remove…** deletes one that Labs downloaded. A file you added yourself stays where it is.
- Training runs only on this computer, one at a time.
- When the model of an agent is not running, the agent says **Model unavailable**. Nabla never switches it to another model by itself.
- This list of computers is only for models. To use Nabla on several computers, see [Your computers](computers.md).
